"""Read the common RTL file list and its named target changes."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from glob import escape
from pathlib import Path
from typing import Annotated

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing_extensions import Self

from ...api.errors import InvalidPackage

Name = Annotated[str, StringConstraints(min_length=1)]

SOURCES_MANIFEST = "sources.yaml"
PACKAGED_SOURCES_MANIFEST = f"rtl/{SOURCES_MANIFEST}"

HDL_SUFFIXES = {".sv", ".v"}
HEADER_SUFFIXES = {".svh", ".vh"}


class PathChanges(BaseModel):
    """Add and exclude paths relative to a target's common input list."""

    model_config = ConfigDict(extra="forbid", strict=True)

    prepend: list[Name] = Field(default_factory=list)
    add: list[Name] = Field(default_factory=list)
    exclude: list[Name] = Field(default_factory=list)


class Target(BaseModel):
    """Changes applied to the common inputs for one selected target."""

    model_config = ConfigDict(extra="forbid", strict=True)

    sources: list[Name] | PathChanges | None = None
    incdirs: list[Name] | PathChanges | None = None
    defines: list[Name] = Field(default_factory=list)
    tops: list[Name] = Field(default_factory=list)


class SourcesManifest(BaseModel):
    """Common compile inputs and the targets available in a repository."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        title="Vectra RTL sources",
        json_schema_extra={"$schema": "https://json-schema.org/draft/2020-12/schema"},
    )

    sources: list[Name] = Field(default_factory=lambda: ["."])
    exclude: list[Name] = Field(default_factory=list)
    incdirs: list[Name] | None = None
    single_unit: bool = Field(
        default=False,
        description="Compile discovered headers in the root project and all RTL dependencies.",
    )
    defines: list[Name] = Field(default_factory=list)
    targets: dict[Name, Target] = Field(default_factory=dict)
    default_target: Name | None = None

    @classmethod
    def load(cls, root: Path, *, manifest_path: Path | None = None) -> Self:
        path = root / SOURCES_MANIFEST if manifest_path is None else manifest_path
        if manifest_path is None and not path.exists():
            return cls()
        if not path.resolve().is_relative_to(root):
            raise InvalidPackage(f"Source manifest escapes the source tree: {path}")
        try:
            manifest = cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, yaml.YAMLError) as error:
            raise InvalidPackage(f"Invalid source manifest {path}: {error}") from error
        if manifest.default_target is not None:
            manifest.select(manifest.default_target, path)
        return manifest

    def select(self, target: str | None, description: object) -> Target:
        """Use the declared default target or the common inputs when none is selected."""
        name = self.default_target if target is None else target
        if name is None:
            return Target()
        if name not in self.targets:
            raise InvalidPackage(f"Unknown RTL target {name!r} in {description}")
        return self.targets[name]

    def compilation_files(self, root: Path, target: Target) -> tuple[Path, ...]:
        """Resolve HDL files for the selected target."""
        return _target_paths(
            root, self.sources, target.sources, _source_files, exclude=self.exclude
        )

    def header_files(
        self, root: Path, target: Target, *, models: tuple[Path, ...], single_unit: bool
    ) -> tuple[Path, ...]:
        """Discover headers needed for compilation or include directory inference."""
        if not single_unit and (self.incdirs is not None or isinstance(target.incdirs, list)):
            return ()
        return _target_paths(
            root,
            tuple(map(str, models)) if models else self.sources,
            target.sources,
            _header_files,
            exclude=self.exclude,
        )

    def include_dirs(
        self, root: Path, target: Target, *, headers: tuple[Path, ...]
    ) -> tuple[Path, ...]:
        """Resolve the selected include search path."""
        common = self.incdirs
        if common is None:
            common = [str(header.parent) for header in headers]
        return _target_paths(root, common, target.incdirs, _include_dirs)


def _target_paths(
    root: Path,
    common: Iterable[str],
    target: list[str] | PathChanges | None,
    expand: Callable[[Path, Iterable[str]], Iterable[Path]],
    *,
    exclude: Iterable[str] = (),
) -> tuple[Path, ...]:
    if isinstance(target, list):
        return tuple(dict.fromkeys(expand(root, target)))

    excluded = tuple(_paths(root, exclude, optional=True))
    base = tuple(path for path in expand(root, common) if _kept(path, excluded))
    if target is None:
        return tuple(dict.fromkeys(base))

    paths = (*expand(root, target.prepend), *base, *expand(root, target.add))
    excluded = tuple(_paths(root, target.exclude, optional=True))
    return tuple(path for path in dict.fromkeys(paths) if _kept(path, excluded))


def _include_dirs(root: Path, entries: Iterable[str]) -> tuple[Path, ...]:
    directories = tuple(_paths(root, entries, glob_filter=Path.is_dir))
    if any(not path.is_dir() for path in directories):
        raise InvalidPackage(f"Include paths must be directories in {root}")
    return directories


def _header_files(root: Path, entries: Iterable[str]) -> Iterable[Path]:
    """Find headers in selected trees and alongside selected HDL files."""
    scopes: dict[Path, bool] = {}
    for path in _paths(root, entries):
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


def _source_files(root: Path, sources: Iterable[str]) -> tuple[Path, ...]:
    files = []
    for path in _paths(root, sources):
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


def _paths(
    root: Path,
    entries: Iterable[str],
    *,
    optional: bool = False,
    glob_filter: Callable[[Path], bool] | None = None,
) -> Iterable[Path]:
    for entry in entries:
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
            raise InvalidPackage(f"Missing source path in {root / SOURCES_MANIFEST}: {resolved}")


def _absolute(root: Path, path: Path) -> Path:
    return _resolve(root / path, None if path.is_absolute() else root)


def _resolve(path: Path, root: Path | None) -> Path:
    resolved = path.resolve()
    if root is not None and not resolved.is_relative_to(root):
        raise InvalidPackage(f"Source path escapes the source tree {root}: {path}")
    return resolved
