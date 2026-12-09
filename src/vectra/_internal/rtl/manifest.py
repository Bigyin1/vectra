"""Read the common RTL file list and its named target changes."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from glob import escape
from os import environ
from pathlib import Path
from typing import Annotated

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing_extensions import Self

from ...api.errors import InvalidPackage

Name = Annotated[str, StringConstraints(min_length=1)]
TopName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

SOURCES_MANIFEST = "sources.yaml"
PACKAGED_SOURCES_MANIFEST = f"rtl/{SOURCES_MANIFEST}"

HDL_SUFFIXES = {".sv", ".v"}
HEADER_SUFFIXES = {".svh", ".vh"}
_ENVIRONMENT_NAME = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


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


class PathChanges(BaseModel):
    """Prepend, append, and exclude paths in an input list."""

    model_config = ConfigDict(extra="forbid", strict=True)

    prepend: list[Name] = Field(default_factory=list)
    add: list[Name] = Field(default_factory=list)
    exclude: list[Name] = Field(default_factory=list)


class Target(BaseModel):
    """Changes applied to the common inputs for one selected target."""

    model_config = ConfigDict(extra="forbid", strict=True)

    sources: list[Name] | PathChanges | None = None
    incdirs: list[Name] | PathChanges | None = None
    vlibs: list[Name] | PathChanges | None = None
    defines: list[Name] = Field(default_factory=list)
    tops: list[TopName] = Field(default_factory=list)


class SourcesManifest(BaseModel):
    """Common compile inputs and the targets available in a repository."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        title="Vectra RTL sources",
        json_schema_extra={"$schema": "https://json-schema.org/draft/2020-12/schema"},
    )

    sources: list[Name] | PathChanges = Field(default_factory=lambda: ["."])
    incdirs: list[Name] | None = None
    vlibs: list[Name] = Field(default_factory=list)
    single_unit: bool = Field(
        default=False,
        description="Place selected headers first in each RTL component.",
    )
    defines: list[Name] = Field(default_factory=list)
    targets: dict[Name, Target] = Field(default_factory=dict)
    release_target: Name | None = None
    sim_target: Name | None = None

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
            manifest = cls.model_validate(data)
        except (OSError, ValueError, yaml.YAMLError) as error:
            raise InvalidPackage(f"Invalid source manifest {path}: {error}") from error
        for field, name in (
            ("release_target", manifest.release_target),
            ("sim_target", manifest.sim_target),
        ):
            if name is not None and name not in manifest.targets:
                raise InvalidPackage(f"Unknown RTL target {name!r} for {field} in {path}")
        return manifest

    def select(
        self, target: str | None, description: object, *, simulation: bool = False
    ) -> Target:
        """Use the command's default target or common inputs when none is selected."""
        if target is None:
            target = self.sim_target if simulation else self.release_target
        if target is None:
            return Target()
        if target not in self.targets:
            raise InvalidPackage(f"Unknown RTL target {target!r} in {description}")
        return self.targets[target]

    def compilation_files(self, paths: SourcePaths, target: Target) -> tuple[Path, ...]:
        """Resolve HDL files for the selected target."""
        return _target_paths(paths, self.sources, target.sources, _source_files)

    def include_dirs(
        self, paths: SourcePaths, target: Target, *, models: tuple[Path, ...] = ()
    ) -> tuple[Path, ...]:
        """Resolve explicit include directories or discover them from the sources."""
        common = self.incdirs
        if common is None and not isinstance(target.incdirs, list):
            headers = _target_paths(
                paths,
                tuple(map(str, models)) if models else self.sources,
                target.sources,
                _header_files,
            )
            common = [str(header.parent) for header in headers]
        return _target_paths(paths, common or (), target.incdirs, _include_dirs)

    def verilog_libraries(self, paths: SourcePaths, target: Target) -> tuple[Path, ...]:
        """Resolve library files and search directories in their declared order."""
        return _target_paths(paths, self.vlibs, target.vlibs, _library_paths)


def _target_paths(
    paths: SourcePaths,
    common: Iterable[str] | PathChanges,
    target: list[str] | PathChanges | None,
    expand: Callable[[SourcePaths, Iterable[str]], Iterable[Path]],
) -> tuple[Path, ...]:
    if isinstance(target, list):
        return tuple(dict.fromkeys(expand(paths, target)))

    if isinstance(common, PathChanges):
        base = _apply_path_changes(paths, (), common, expand)
    else:
        base = tuple(path for path in dict.fromkeys(expand(paths, common)) if _kept(path, ()))
    if target is None:
        return base
    return _apply_path_changes(paths, base, target, expand)


def _apply_path_changes(
    paths: SourcePaths,
    base: tuple[Path, ...],
    changes: PathChanges,
    expand: Callable[[SourcePaths, Iterable[str]], Iterable[Path]],
) -> tuple[Path, ...]:
    edited = (*expand(paths, changes.prepend), *base, *expand(paths, changes.add))
    excluded = tuple(paths.resolve(changes.exclude, optional=True))
    return tuple(path for path in dict.fromkeys(edited) if _kept(path, excluded))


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


def _source_files(paths: SourcePaths, sources: Iterable[str]) -> tuple[Path, ...]:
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
                not is_directory and suffix in HEADER_SUFFIXES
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
