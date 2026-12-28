"""Validate sources.yaml and select targets and tops."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)
from typing_extensions import Self

from ... import PACKAGED_SOURCES_MANIFEST, SOURCES_MANIFEST
from ...config import _read_yaml
from ...errors import InvalidPackage
from ...log_sections import source_location
from .fileset import FileSet, Name, TopName, expand_files
from .tool_options import SimulationOptions, SlangOptions

TARGET_PATTERN = r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$"
TargetName = Annotated[str, StringConstraints(pattern=TARGET_PATTERN)]


class Target(BaseModel):
    """File Sets, tool arguments, and RTL dependency target requests."""

    model_config = ConfigDict(extra="forbid", strict=True)

    filesets: list[Name] = Field(default_factory=list)
    defines: list[Name] = Field(default_factory=list)
    tops: list[TopName] | None = None
    dependency_targets: dict[Name, TargetName] = Field(default_factory=dict)
    # Editors know the built-in options. At runtime only the invoked tool validates them.
    tools: dict[str, dict[str, object]] = Field(
        default_factory=dict,
        json_schema_extra={
            "properties": {
                "slang": SlangOptions.model_json_schema(),
                "xcelium": SimulationOptions.model_json_schema(),
                "vcs": SimulationOptions.model_json_schema(),
                "verilator": SimulationOptions.model_json_schema(),
            }
        },
    )


@dataclass(frozen=True)
class SelectedTarget:
    """The selected declaration and its dependency target."""

    name: str
    definition: Target

    @property
    def dependency_default(self) -> str:
        return "verif" if self.name == "sim" else self.name

    @property
    def filesets(self) -> tuple[str, ...]:
        return tuple(self.definition.filesets)


class RtlOptions(BaseModel):
    """Options for collecting source files across targets."""

    model_config = ConfigDict(extra="forbid", strict=True)
    auto_incdirs: bool = False
    sort_packages: bool = True


def _expand_target(value: object) -> object:
    """A list in a target names its ordered File Sets."""
    return {"filesets": value} if isinstance(value, list) else value


FileSetEntry = Annotated[
    FileSet, BeforeValidator(expand_files, json_schema_input_type=FileSet | list[Name])
]
TargetEntry = Annotated[
    Target, BeforeValidator(_expand_target, json_schema_input_type=Target | list[Name])
]


class SourcesManifest(RtlOptions):
    """Common compile inputs and the targets available in a repository."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        title="Vectra RTL sources",
        json_schema_extra={"$schema": "https://json-schema.org/draft/2020-12/schema"},
    )

    filesets: dict[Name, FileSetEntry] = Field(default_factory=dict)
    targets: dict[TargetName, TargetEntry] = Field(min_length=1)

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
        if not path.resolve().is_relative_to(root):
            raise InvalidPackage(f"Source manifest escapes the source tree: {path}")
        try:
            data = _read_yaml(path)
            if dependency:
                # Only header discovery can be overridden by a dependency.
                data.pop("sort_packages", None)
            return cls.model_validate(data)
        except (OSError, ValueError) as error:
            raise InvalidPackage(
                f"Invalid source manifest {source_location(path)}: {error}"
            ) from error

    @classmethod
    def local(cls, root: Path, *, track_sources: bool | None = None) -> Self:
        """Read a working manifest without resolving dependencies or expanding outputs."""
        packaged = root / PACKAGED_SOURCES_MANIFEST
        if track_sources is None:
            # Shell completion has only the recipe path.
            track_sources = (root / SOURCES_MANIFEST).is_file() or not packaged.is_file()
        if track_sources:
            return cls.load(root)
        return cls.load(packaged.parent, manifest_path=packaged)

    def select(self, target: str | None = None) -> SelectedTarget:
        """Only an omitted request can select the sole declared target implicitly."""
        if target is None:
            if len(self.targets) != 1:
                raise InvalidPackage(f"Select an RTL target with -t: {', '.join(self.targets)}")
            target = next(iter(self.targets))
        name = str(target)
        if name not in self.targets:
            choices = ", ".join(self.targets)
            raise InvalidPackage(f"Unknown RTL target {name!r}. Choose one of {choices}")
        return SelectedTarget(name, self.targets[name])
