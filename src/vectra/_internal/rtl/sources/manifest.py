"""Validate sources.yaml and select targets and tops."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import yaml  # type: ignore[import-untyped]
from frozendict import frozendict
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)
from pydantic.json_schema import JsonSchemaValue
from typing_extensions import Self

from ... import PACKAGED_SOURCES_MANIFEST, SOURCES_MANIFEST
from ...config import _read_yaml, _UniqueKeyLoader
from ...errors import InvalidPackage
from ...log_sections import source_location
from ..model import Hook, HookPhase
from .fileset import (
    RESERVED_FLAGS,
    FileEntry,
    FileSet,
    FlagName,
    Name,
    SelectorName,
    TopName,
    expand_files,
)
from .tool_options import Argument, SimulationOptions, SlangOptions

TARGET_PATTERN = r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$"
TargetName = Annotated[str, StringConstraints(pattern=TARGET_PATTERN)]


_LIST_KEYS = ("filesets", "defines", "tops")


class _SourcesLoader(_UniqueKeyLoader):
    """Expand each target before a later YAML merge can overwrite its append keys."""

    def construct_document(self, node: yaml.Node) -> object:
        if isinstance(node, yaml.MappingNode):
            for key, targets in node.value:
                if key.value == "targets" and isinstance(targets, yaml.MappingNode):
                    self._prepare_targets(targets)
        return super().construct_document(node)

    def _prepare_targets(self, targets: yaml.MappingNode) -> None:
        for _, target in targets.value:
            if isinstance(target, yaml.MappingNode):
                self._expand_lists(target)

    def _expand_lists(self, target: yaml.MappingNode) -> None:
        self.flatten_mapping(target)
        if any(not isinstance(key, yaml.ScalarNode) for key, _ in target.value):
            raise ValueError(f"Expected scalar target keys at {target.start_mark}")
        fields = {key.value: (key, value) for key, value in target.value}
        for name in _LIST_KEYS:
            extra = fields.pop(f"{name}_append", None)
            if extra is None:
                continue
            key, items = extra
            base = (
                fields[name][1]
                if name in fields
                else yaml.SequenceNode("tag:yaml.org,2002:seq", [])
            )
            if not isinstance(base, yaml.SequenceNode) or not isinstance(items, yaml.SequenceNode):
                raise ValueError(f"{name} and {key.value} must be lists at {key.start_mark}")
            fields[name] = (
                yaml.ScalarNode(key.tag, name),
                yaml.SequenceNode(items.tag, [*base.value, *items.value]),
            )
        target.value = list(fields.values())


class TargetInputs(BaseModel):
    """Inputs that can be added conditionally to a target."""

    model_config = ConfigDict(extra="forbid", strict=True)

    filesets: list[Name] = Field(default_factory=list)
    defines: list[Name] = Field(default_factory=list)


def _target_schema(schema: JsonSchemaValue) -> None:
    properties = schema["properties"]
    if isinstance(properties, dict):
        for name in _LIST_KEYS:
            properties[f"{name}_append"] = {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
            }


EnvName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
EnvValue = Annotated[str, StringConstraints(pattern=r"^[^\x00\r\n]*$")]


class Script(BaseModel):
    """An argument vector and environment scoped to one hook invocation."""

    model_config = ConfigDict(extra="forbid", strict=True)
    cmd: list[Argument] = Field(min_length=1)
    env: dict[EnvName, EnvValue] = Field(
        default_factory=dict, json_schema_extra={"additionalProperties": False}
    )

    def resolve(self, name: str, root: Path) -> Hook:
        cmd = tuple(arg.replace("${ROOT}", str(root)) for arg in self.cmd)
        env = {key: value.replace("${ROOT}", str(root)) for key, value in self.env.items()}
        return Hook(name, cmd, env)


class Target(TargetInputs):
    """File Sets, tool arguments and build flags for a local command."""

    model_config = ConfigDict(json_schema_extra=_target_schema)
    select: dict[SelectorName, Annotated[dict[Name, TargetInputs], Field(min_length=1)]] = Field(
        default_factory=dict, json_schema_extra={"additionalProperties": False}
    )
    hooks: dict[HookPhase, list[Name]] = Field(default_factory=dict)
    tops: list[TopName] | None = None
    flags: dict[FlagName, Name | bool | int] = Field(
        default_factory=dict,
        json_schema_extra={
            "additionalProperties": False,
            "propertyNames": {"not": {"enum": list(RESERVED_FLAGS)}},
        },
    )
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

    def referenced_filesets(self) -> set[str]:
        """Include conditional references even when their flags are inactive."""
        names = set(self.filesets)
        for cases in self.select.values():
            for case in cases.values():
                names.update(case.filesets)
        return names


@dataclass(frozen=True)
class SelectedTarget:
    """A target and its name in the source manifest."""

    name: str
    definition: Target

    def resolve_flags(self, overrides: Mapping[str, str] | None = None) -> Mapping[str, str]:
        """Resolve the root defaults and launcher flags once for the full graph."""
        flags = {
            key: str(value).lower() if isinstance(value, bool) else str(value)
            for key, value in self.definition.flags.items()
        }
        flags.update(overrides or {})
        flags["target"] = self.name
        for key, value in flags.items():
            if not key.strip() or not value.strip():
                raise InvalidPackage(f"RTL flag {key!r} needs a non-empty name and value")
        return frozendict(flags)


class RtlOptions(BaseModel):
    """Options for collecting source files across targets."""

    model_config = ConfigDict(extra="forbid", strict=True)
    sort_packages: bool = True


def _expand_target(value: object) -> object:
    """A list in a target names its ordered File Sets."""
    return {"filesets": value} if isinstance(value, list) else value


FileSetEntry = Annotated[
    FileSet, BeforeValidator(expand_files, json_schema_input_type=FileSet | list[FileEntry])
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

    scripts: dict[Name, Script] = Field(default_factory=dict)
    filesets: dict[Name, FileSetEntry] = Field(default_factory=dict)
    targets: dict[TargetName, TargetEntry] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_targets(self) -> Self:
        for name, target in self.targets.items():
            if reserved := target.flags.keys() & RESERVED_FLAGS:
                raise ValueError(f"Reserved RTL flags in {name}: {', '.join(sorted(reserved))}")
            scripts = {script for group in target.hooks.values() for script in group}
            if unknown := scripts - self.scripts.keys():
                raise ValueError(f"Unknown scripts for {name}: {', '.join(sorted(unknown))}")
            missing = target.referenced_filesets() - self.filesets.keys()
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
            data = _read_yaml(path, loader=_SourcesLoader)
            if dependency:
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
