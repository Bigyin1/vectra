"""Validate sources.yaml and select targets and tops."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing_extensions import Self

from ... import SOURCES_MANIFEST
from ...config import RtlOptions, _read_yaml
from ...errors import InvalidPackage
from ...log_sections import source_location
from ..model import RtlTarget
from .fileset import FileSet, Name, TopName

TargetName = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$")]
_DEPENDENCY_MODES = {
    **{target.value: target.value for target in RtlTarget},
    RtlTarget.SIM.value: RtlTarget.VERIF.value,
}


class Target(BaseModel):
    """File Sets, tool arguments, and RTL dependency target requests."""

    model_config = ConfigDict(extra="forbid", strict=True)

    filesets: list[Name] = Field(default_factory=list)
    defines: list[Name] = Field(default_factory=list)
    tops: list[TopName] | None = None
    dependency_targets: dict[Name, TargetName] = Field(default_factory=dict)


@dataclass(frozen=True)
class SelectedTarget:
    """The selected target and its defaults for files and dependencies."""

    name: str
    definition: Target
    dependency_default: str

    @property
    def filesets(self) -> tuple[str, ...]:
        return tuple(self.definition.filesets)


class SlangOptions(BaseModel):
    """Additional driver arguments for the explicit Slang check."""

    model_config = ConfigDict(extra="forbid")
    args: tuple[str, ...] = ()


class SourcesManifest(RtlOptions):
    """Common compile inputs and the targets available in a repository."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        title="Vectra RTL sources",
        json_schema_extra={"$schema": "https://json-schema.org/draft/2020-12/schema"},
    )

    # Validate tool-specific options only for the command that consumes them.
    slang: dict[str, object] = Field(
        default_factory=dict, json_schema_extra=SlangOptions.model_json_schema()
    )
    filesets: dict[Name, FileSet] = Field(default_factory=dict)
    targets: dict[TargetName, Target] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_targets(self) -> Self:
        for name, target in self.targets.items():
            missing = set(target.filesets) - self.filesets.keys()
            if missing:
                raise ValueError(f"Unknown File Sets for {name}: {', '.join(sorted(missing))}")
        return self

    @classmethod
    def load(
        cls, root: Path, *, manifest_path: Path | None = None, dependency: bool = False
    ) -> Self:
        path = root / SOURCES_MANIFEST if manifest_path is None else manifest_path
        if manifest_path is None and not path.exists():
            return cls()
        if not path.resolve().is_relative_to(root):
            raise InvalidPackage(f"Source manifest escapes the source tree: {path}")
        try:
            data = _read_yaml(path)
            if dependency:
                # Only header discovery can be overridden by a dependency.
                for field in ("single_unit", "sort_packages", "tool_cwd", "slang"):
                    data.pop(field, None)
            return cls.model_validate(data)
        except (OSError, ValueError) as error:
            raise InvalidPackage(
                f"Invalid source manifest {source_location(path)}: {error}"
            ) from error

    @property
    def target_names(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((*map(str, RtlTarget), *self.targets)))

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
