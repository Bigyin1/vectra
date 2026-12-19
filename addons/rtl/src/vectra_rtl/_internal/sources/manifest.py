"""Validate sources.yaml and select targets and tops."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from itertools import chain
from os import environ
from pathlib import Path
from typing import Annotated

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing_extensions import Self

from vectra.api.config import UniqueKeyLoader
from vectra.api.diagnostics import source_location
from vectra.api.errors import InvalidPackage

from ..model import RtlTarget
from .fileset import FileSet, Name, TopName
from .paths import ENVIRONMENT_NAME, HDL_SUFFIXES, SOURCES_MANIFEST, SourcePaths, available_matches

TargetName = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$")]
_DEPENDENCY_MODES = {
    **{target.value: target.value for target in RtlTarget},
    RtlTarget.SIM.value: RtlTarget.VERIF.value,
}


class TopDiscovery(BaseModel):
    """Match filename stems in selected local File Sets."""

    model_config = ConfigDict(extra="forbid", strict=True)

    filesets: list[Name] = Field(alias="from", min_length=1)
    patterns: list[TopName] = Field(
        default=["tb", "tb_*", "*_tb"],
        description="Case-insensitive globs for filenames without extensions.",
    )


class Target(BaseModel):
    """File Sets, tool arguments, and RTL dependency target requests."""

    model_config = ConfigDict(extra="forbid", strict=True)

    filesets: list[Name] = Field(default_factory=list)
    defines: list[Name] = Field(default_factory=list)
    tops: list[TopName] | TopDiscovery = Field(default_factory=list)
    dependency_targets: dict[Name, TargetName] = Field(default_factory=dict)

    @property
    def declared_tops(self) -> tuple[str, ...]:
        """Only explicit names can identify a published design."""
        return tuple(dict.fromkeys(self.tops)) if isinstance(self.tops, list) else ()


@dataclass(frozen=True)
class SelectedTarget:
    """The selected target and its defaults for files and dependencies."""

    name: str
    definition: Target
    dependency_default: str

    @property
    def filesets(self) -> tuple[str, ...]:
        return tuple(self.definition.filesets)


class SourcesManifest(BaseModel):
    """Common compile inputs and the targets available in a repository."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        title="Vectra RTL sources",
        json_schema_extra={"$schema": "https://json-schema.org/draft/2020-12/schema"},
    )

    auto_incdirs: bool = Field(
        default=False, description="Discover header directories. Inherit from root when omitted."
    )
    sort_packages: bool = Field(default=True, description="Order packages within each File Set.")
    single_unit: bool = Field(default=True, description="Use a shared compilation unit.")
    filesets: dict[Name, FileSet] = Field(default_factory=dict)
    targets: dict[TargetName, Target] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_targets(self) -> Self:
        for name, target in self.targets.items():
            missing = set(target.filesets) - self.filesets.keys()
            if missing:
                raise ValueError(f"Unknown File Sets for {name}: {', '.join(sorted(missing))}")
            if isinstance(target.tops, TopDiscovery):
                missing = set(target.tops.filesets).difference(target.filesets)
                if missing:
                    raise ValueError(
                        f"{name}.tops.from must reference File Sets selected by the target. "
                        f"Not selected: {', '.join(sorted(missing))}"
                    )
        return self

    @classmethod
    def load(cls, root: Path, *, manifest_path: Path | None = None) -> Self:
        path = root / SOURCES_MANIFEST if manifest_path is None else manifest_path
        if manifest_path is None and not path.exists():
            return cls()
        if not path.resolve().is_relative_to(root):
            raise InvalidPackage(f"Source manifest escapes the source tree: {path}")
        try:
            with path.open(encoding="utf-8") as stream:
                data = yaml.load(stream, Loader=UniqueKeyLoader)  # noqa: S506 - safe loader subclass
            return cls.model_validate({} if data is None else data)
        except (OSError, ValueError, yaml.YAMLError) as error:
            raise InvalidPackage(
                f"Invalid source manifest {source_location(path)}: {error}"
            ) from error

    @property
    def target_names(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((*map(str, RtlTarget), *self.targets)))

    def _model_entries(self) -> Iterable[str]:
        for definition in self.filesets.values():
            for item in definition.all_selections():
                yield from chain(item.add, item.vlibs, item.exclude)

    def source_paths(self, root: Path, variables: Mapping[str, str]) -> SourcePaths:
        """Bind referenced environment values before any deferred model lookup."""
        values = dict(variables)
        for entry in self._model_entries():
            for name in ENVIRONMENT_NAME.findall(entry):
                values.setdefault(name, environ.get(name, ""))
        return SourcePaths(root, values)

    def skipped_omission_roots(
        self, paths: SourcePaths, selected: tuple[str, ...]
    ) -> Iterable[Path]:
        """Protect skipped models during lookup, even outside the final tool inputs."""
        for name, definition in self.filesets.items():
            if not definition.blackbox:
                continue
            if name in selected and not definition.exclude and not definition.select:
                # The selected inputs already protect these paths.
                continue
            for item in definition.all_selections():
                entries = chain(item.add, item.vlibs)
                yield from (
                    paths.canonical(match.path) for match in available_matches(paths, entries)
                )

    def resolve_tops(
        self, target: SelectedTarget, files_for: Callable[[str], Iterable[Path]]
    ) -> tuple[str, ...]:
        """Resolve local tops after applying File Set selectors and exclusions."""
        discovery = target.definition.tops
        if not isinstance(discovery, TopDiscovery):
            return target.definition.declared_tops
        globs = tuple(pattern.casefold() for pattern in discovery.patterns)
        tops: list[str] = []
        for name in dict.fromkeys(discovery.filesets):
            if self.filesets[name].blackbox:
                continue
            tops.extend(
                path.stem
                for path in files_for(name)
                if path.suffix.lower() in HDL_SUFFIXES
                and any(fnmatchcase(path.stem.casefold(), pattern) for pattern in globs)
            )
        return tuple(dict.fromkeys(tops))

    def select(self, target: str | None = None) -> SelectedTarget:
        """Use a whole target definition and keep the requested dependency mode."""
        name = RtlTarget.DEFAULT.value if target is None else str(target)
        mode = _DEPENDENCY_MODES.get(name)
        if definition := self.targets.get(name):
            return SelectedTarget(name, definition, mode or RtlTarget.DEFAULT.value)
        if mode is not None:
            default = self.targets.get(RtlTarget.DEFAULT, Target())
            return SelectedTarget(RtlTarget.DEFAULT.value, default, mode)
        choices = ", ".join(self.target_names)
        raise InvalidPackage(f"Unknown RTL target {name!r}. Choose one of {choices}")
