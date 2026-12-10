"""Read and resolve the File Sets that make up an RTL target."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property
from glob import escape
from graphlib import CycleError, TopologicalSorter
from os import environ
from pathlib import Path
from typing import Annotated, Literal

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing_extensions import Self

from ...api._rtl_configuration import BuildContext, RtlTarget
from ...api.errors import InvalidPackage

Name = Annotated[str, StringConstraints(min_length=1)]
TopName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
TargetName = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$")]

SOURCES_MANIFEST = "sources.yaml"
PACKAGED_SOURCES_MANIFEST = f"rtl/{SOURCES_MANIFEST}"

HDL_SUFFIXES = {".sv", ".v"}
HEADER_SUFFIXES = {".svh", ".vh"}
_ENVIRONMENT_NAME = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_COMPOSITION: dict[str, tuple[str, ...]] = {
    RtlTarget.LINT: ("rtl",),
    RtlTarget.SYNTH: ("rtl",),
    RtlTarget.FPGA: ("rtl",),
    RtlTarget.SIM: ("rtl", "models", "testbench"),
    RtlTarget.VERIF: ("rtl", "models"),
}
_STANDARD_FILESETS = frozenset(_COMPOSITION[RtlTarget.SIM])


class _UniqueKeyLoader(yaml.SafeLoader):  # type: ignore[misc]
    """Reject repeated keys in source manifest mappings."""

    def compose_mapping_node(self, anchor: str | None) -> yaml.MappingNode:
        mapping: yaml.MappingNode = super().compose_mapping_node(anchor)
        seen: set[tuple[str, str]] = set()
        for key, _ in mapping.value:
            if not isinstance(key, yaml.ScalarNode):
                continue
            identity = (key.tag, key.value)
            if identity in seen:
                raise yaml.constructor.ConstructorError(
                    "while reading a mapping",
                    mapping.start_mark,
                    f"duplicate key {key.value!r}",
                    key.start_mark,
                )
            seen.add(identity)
        return mapping


class FileSelection(BaseModel):
    """Files and search paths contributed by a File Set or a matched selector."""

    model_config = ConfigDict(extra="forbid", strict=True)

    add: list[Name] = Field(default_factory=list)
    exclude: list[Name] = Field(default_factory=list)
    incdirs: list[Name] | None = None
    vlibs: list[Name] = Field(default_factory=list)


class SelectorCases(BaseModel):
    """Map resolved parameter values to File Set changes."""

    model_config = ConfigDict(extra="forbid", strict=True)

    cases: dict[Name, FileSelection] = Field(min_length=1)


class ConanOptionSelector(SelectorCases):
    """Select a case using the current package's Conan option."""

    conan_option: Name


class ContextSelector(SelectorCases):
    """Select a case using the flow's build context."""

    context: Literal["eda_vendor"]


Selector = ConanOptionSelector | ContextSelector


def _selector_key(selector: Selector) -> tuple[str, str]:
    if isinstance(selector, ConanOptionSelector):
        return "Conan option", selector.conan_option
    return "build context", selector.context


class FileSet(FileSelection):
    """A named group of source files with optional configuration alternatives."""

    select: list[Selector] = Field(default_factory=list)
    discover_tops: bool | None = Field(
        default=None,
        description="Discover testbench tops by filename. Enabled by default for testbench.",
    )

    @model_validator(mode="after")
    def _check_select(self) -> Self:
        seen: set[tuple[str, str]] = set()
        for selector in self.select:
            kind, field = _selector_key(selector)
            if (kind, field) in seen:
                raise ValueError(f"Duplicate select group for {kind} {field!r}")
            seen.add((kind, field))
        return self

    def selected(
        self, options: Mapping[str, str], context: BuildContext, description: str
    ) -> tuple[FileSelection, ...]:
        matching = []
        for selector in self.select:
            kind, field = _selector_key(selector)
            value = (
                options.get(field)
                if isinstance(selector, ConanOptionSelector)
                else context.eda_vendor
            )
            if value is None:
                raise InvalidPackage(f"{description}: {kind} {field!r} is missing")
            if value not in selector.cases:
                raise InvalidPackage(f"{description}: {kind} {field!r} has no case for {value!r}")
            matching.append(selector.cases[value])
        return tuple(matching)


class Target(BaseModel):
    """File Sets, tool arguments, and target requests for direct RTL dependencies."""

    model_config = ConfigDict(extra="forbid", strict=True)

    extends: TargetName | None = Field(
        default=None,
        description="Parent target. Omit to inherit from default or set to null to opt out.",
    )
    filesets: list[Name] | None = None
    defines: list[Name] = Field(default_factory=list)
    tops: list[TopName] | None = None
    dependency_targets: dict[Name, TargetName] = Field(default_factory=dict)

    def parent_name(self, name: str) -> str | None:
        """Find the explicit or implicit parent of a target."""
        if name == RtlTarget.DEFAULT or "extends" in self.model_fields_set:
            return self.extends
        return RtlTarget.DEFAULT.value

    def resolve(self, name: str, parent: Target | None) -> Target:
        """Combine this definition with its resolved parent and built-in File Sets."""
        target = self
        if parent is not None:
            overrides = self.model_dump(exclude_unset=True, exclude={"extends"})
            if self.defines:
                defines = {
                    value.partition("=")[0]: value for value in (*parent.defines, *self.defines)
                }
                overrides["defines"] = list(defines.values())
            if self.dependency_targets:
                overrides["dependency_targets"] = (
                    parent.dependency_targets | self.dependency_targets
                )
            target = parent.model_copy(update=overrides)
        if target.filesets is None and name != RtlTarget.DEFAULT:
            filesets = _COMPOSITION.get(name, _COMPOSITION[RtlTarget.SYNTH])
            return target.model_copy(update={"filesets": list(filesets)})
        return target


@dataclass(frozen=True)
class SelectedTarget:
    """The selected target and its defaults for files and dependencies."""

    name: str
    definition: Target
    dependency_default: str

    @property
    def filesets(self) -> tuple[str, ...]:
        if self.definition.filesets is None:
            return _COMPOSITION[RtlTarget.SYNTH]
        return tuple(self.definition.filesets)


class SourcesManifest(BaseModel):
    """Common compile inputs and the targets available in a repository."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        title="Vectra RTL sources",
        json_schema_extra={"$schema": "https://json-schema.org/draft/2020-12/schema"},
    )

    filesets: dict[Name, FileSet] = Field(default_factory=dict)
    single_unit: bool = Field(
        default=False,
        description="Compile discovered headers in single-unit order.",
    )
    targets: dict[TargetName, Target] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_targets(self) -> Self:
        for name, target in self._resolved_targets.items():
            missing = set(target.filesets or ()) - self.filesets.keys() - _STANDARD_FILESETS
            if missing:
                raise ValueError(f"Unknown File Sets for {name}: {', '.join(sorted(missing))}")
        return self

    @cached_property
    def _resolved_targets(self) -> dict[str, Target]:
        targets = {name: self.targets.get(name) or Target() for name in self.target_names}
        parents = {name: target.parent_name(name) for name, target in targets.items()}
        graph: TopologicalSorter[str] = TopologicalSorter()
        for name, parent in parents.items():
            if parent is None:
                graph.add(name)
            elif parent in targets:
                graph.add(name, parent)
            else:
                raise ValueError(f"RTL target {name!r} extends unknown target {parent!r}")

        resolved: dict[str, Target] = {}
        try:
            for name in graph.static_order():
                parent = parents[name]
                resolved[name] = targets[name].resolve(
                    name, resolved[parent] if parent is not None else None
                )
        except CycleError as error:
            cycle = " -> ".join(error.args[1])
            raise ValueError(f"Cycle in RTL target inheritance: {cycle}") from error
        return resolved

    @classmethod
    def load(cls, root: Path, *, manifest_path: Path | None = None) -> Self:
        path = root / SOURCES_MANIFEST if manifest_path is None else manifest_path
        if manifest_path is None and not path.exists():
            return cls()
        if not path.resolve().is_relative_to(root):
            raise InvalidPackage(f"Source manifest escapes the source tree: {path}")
        try:
            with path.open(encoding="utf-8") as stream:
                data = yaml.load(stream, Loader=_UniqueKeyLoader)  # noqa: S506 - safe loader subclass
            return cls.model_validate({} if data is None else data)
        except (OSError, ValueError, yaml.YAMLError) as error:
            raise InvalidPackage(f"Invalid source manifest {path}: {error}") from error

    @property
    def target_names(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((*map(str, RtlTarget), *self.targets)))

    def discovers_tops(self, name: str) -> bool:
        definition = self.filesets.get(name)
        if definition is not None and definition.discover_tops is not None:
            return definition.discover_tops
        return name == "testbench"

    def select(self, target: str | None = None, *, dependency: bool = False) -> SelectedTarget:
        """Resolve a declared target, with conventions for built-in names."""
        name = RtlTarget.DEFAULT.value if target is None else str(target)
        child_target = name if name in _COMPOSITION else RtlTarget.DEFAULT.value
        if name == RtlTarget.SIM:
            child_target = RtlTarget.VERIF.value
        if dependency and name in _COMPOSITION and name not in self.targets:
            name = RtlTarget.DEFAULT.value
        if name in self._resolved_targets:
            return SelectedTarget(name, self._resolved_targets[name], child_target)
        choices = ", ".join(self.target_names)
        raise InvalidPackage(f"Unknown RTL target {name!r}. Choose one of {choices}")


@dataclass(frozen=True)
class FileInputs:
    """Expanded paths contributed by one File Set."""

    files: tuple[Path, ...]
    incdirs: tuple[Path, ...]
    vlibs: tuple[Path, ...]


def resolve_fileset(
    paths: SourcePaths,
    definition: FileSet,
    cases: tuple[FileSelection, ...],
    *,
    single_unit: bool = False,
) -> FileInputs:
    """Expand declared additions and apply exclusions in declaration order."""
    selected = (definition, *cases)
    additions = [entry for item in selected for entry in item.add]
    excluded = tuple(
        paths.resolve((entry for item in selected for entry in item.exclude), optional=True)
    )
    candidates = _source_files(paths, additions, single_unit=single_unit)
    files = tuple(path for path in dict.fromkeys(candidates) if _kept(path, excluded))
    incdirs = _fileset_incdirs(paths, additions, excluded=excluded, selected=selected)
    libraries = _library_paths(paths, (entry for item in selected for entry in item.vlibs))
    return FileInputs(files, incdirs, tuple(dict.fromkeys(libraries)))


def _fileset_incdirs(
    paths: SourcePaths,
    additions: list[str],
    *,
    excluded: tuple[Path, ...],
    selected: tuple[FileSelection, ...],
) -> tuple[Path, ...]:
    explicit = [item.incdirs for item in selected if item.incdirs is not None]
    if explicit:
        dirs = _include_dirs(paths, (entry for group in explicit for entry in group))
    else:
        headers = _header_files(paths, additions)
        dirs = tuple(path.parent for path in headers if _kept(path, excluded))
    return tuple(dict.fromkeys(dirs))


def _include_dirs(paths: SourcePaths, entries: Iterable[str]) -> tuple[Path, ...]:
    directories = tuple(paths.resolve(entries, glob_filter=Path.is_dir))
    if any(not path.is_dir() for path in directories):
        raise InvalidPackage(f"Include paths must be directories in {paths.root}")
    return directories


def _library_paths(paths: SourcePaths, entries: Iterable[str]) -> tuple[Path, ...]:
    libraries = tuple(paths.resolve(entries))
    if any(not (path.is_dir() or path.is_file()) for path in libraries):
        raise InvalidPackage(f"Verilog libraries must be files or directories in {paths.root}")
    return libraries


def _header_files(paths: SourcePaths, entries: Iterable[str]) -> Iterable[Path]:
    """Find headers in selected trees and alongside selected HDL files."""
    scopes: dict[Path, bool] = {}
    for path in paths.resolve(entries):
        if ".git" in path.parts:
            continue
        if path.is_dir():
            scopes[path] = True
        elif path.suffix.lower() in HDL_SUFFIXES or path.suffix in HEADER_SUFFIXES:
            scopes.setdefault(path.parent, False)

    for directory, recursive in scopes.items():
        candidates = directory.rglob("*") if recursive else directory.iterdir()
        yield from sorted(
            path
            for path in candidates
            if path.suffix in HEADER_SUFFIXES and ".git" not in path.parts and path.is_file()
        )


def _source_files(
    paths: SourcePaths, sources: Iterable[str], *, single_unit: bool
) -> tuple[Path, ...]:
    root = paths.root
    files = []
    for path in paths.resolve(sources):
        if ".git" in path.parts:
            continue
        is_directory = path.is_dir()
        matches = sorted(path.rglob("*")) if is_directory else (path,)
        for match in matches:
            resolved = _resolve(match, root if path.is_relative_to(root) else None)
            suffix = resolved.suffix
            is_compilation_input = suffix.lower() in HDL_SUFFIXES or (
                (single_unit or not is_directory) and suffix in HEADER_SUFFIXES
            )
            if is_compilation_input and resolved.is_file() and ".git" not in resolved.parts:
                files.append(resolved)
    return tuple(files)


def _kept(path: Path, excluded: tuple[Path, ...]) -> bool:
    return ".git" not in path.parts and not any(path.is_relative_to(parent) for parent in excluded)


@dataclass(frozen=True)
class SourcePaths:
    """Resolve paths for one component from its manifest and variable bindings."""

    root: Path
    variables: Mapping[str, str]

    def resolve(
        self,
        entries: Iterable[str],
        *,
        optional: bool = False,
        glob_filter: Callable[[Path], bool] | None = None,
    ) -> Iterable[Path]:
        root = self.root
        for template in entries:
            entry = self._expand_variables(template)
            path = Path(entry)
            if (root / path).exists():
                yield _absolute(root, path)
            elif escape(entry) != entry:
                base = Path(path.anchor) if path.is_absolute() else root
                pattern = path.relative_to(base) if path.is_absolute() else path
                yield from (
                    _resolve(match, None if path.is_absolute() else root)
                    for match in sorted(base.glob(str(pattern)))
                    if glob_filter is None or glob_filter(match)
                )
            elif not optional:
                resolved = _absolute(root, path)
                raise InvalidPackage(
                    f"Missing source path in {root / SOURCES_MANIFEST}: {resolved}"
                )

    def _expand_variables(self, path: str) -> str:
        def lookup(match: re.Match[str]) -> str:
            name = match[1]
            value = self.variables.get(name, environ.get(name))
            if not value:
                raise InvalidPackage(
                    f"Set environment variable {name} to resolve {path!r} "
                    f"in {self.root / SOURCES_MANIFEST}"
                )
            return value

        return _ENVIRONMENT_NAME.sub(lookup, path)


def _absolute(root: Path, path: Path) -> Path:
    return _resolve(root / path, None if path.is_absolute() else root)


def _resolve(path: Path, root: Path | None) -> Path:
    resolved = path.resolve()
    if root is not None and not resolved.is_relative_to(root):
        raise InvalidPackage(f"Source path escapes the source tree {root}: {path}")
    return resolved
