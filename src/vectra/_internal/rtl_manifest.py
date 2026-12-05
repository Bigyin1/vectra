"""Read the common RTL file list and its named target changes."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field
from typing_extensions import Self

from ..api.errors import InvalidPackage
from .rtl import SOURCES_MANIFEST, Name

HDL_SUFFIXES = {".sv", ".v"}
_LISTED_HDL_SUFFIXES = HDL_SUFFIXES | {".svh"}


class Target(BaseModel):
    """Changes applied to the common files for one selected target."""

    model_config = ConfigDict(extra="forbid", strict=True)

    sources: list[Name] | None = None
    include: list[Name] = Field(default_factory=list)
    exclude: list[Name] = Field(default_factory=list)
    defines: list[Name] = Field(default_factory=list)
    tops: list[Name] = Field(default_factory=list)


class Sources(BaseModel):
    """Common compile inputs and the targets available in a repository."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        title="Vectra RTL sources",
        json_schema_extra={"$schema": "https://json-schema.org/draft/2020-12/schema"},
    )

    sources: list[Name] = Field(default_factory=lambda: ["."])
    exclude: list[Name] = Field(default_factory=list)
    incdirs: list[Name] = Field(default_factory=list)
    packages: list[Name] = Field(default_factory=list)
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
        """Apply replacement, additions and exclusions to the ordinary HDL files."""
        base = (
            _source_files(root, self.sources, self.exclude)
            if target.sources is None
            else _source_files(root, target.sources, ())
        )
        additions = _source_files(root, target.include, ())
        excluded = tuple(_paths(root, target.exclude, optional=True))
        return tuple(path for path in dict.fromkeys((*base, *additions)) if _kept(path, excluded))

    def package_files(self, root: Path) -> tuple[Path, ...]:
        """Expand package files and globs in their declared order."""
        paths = tuple(_paths(root, self.packages, glob_filter=Path.is_file))
        if any(not path.is_file() for path in paths):
            raise InvalidPackage(
                f"HDL packages must name existing files in {root / SOURCES_MANIFEST}"
            )
        return paths

    def include_dirs(self, root: Path) -> tuple[Path, ...]:
        """Read the common include search path in its declared order."""
        directories = tuple(_paths(root, self.incdirs, glob_filter=Path.is_dir))
        if any(not path.is_dir() for path in directories):
            raise InvalidPackage(f"Include paths must be directories in {root}")
        return directories


def _source_files(root: Path, sources: Iterable[str], exclude: Iterable[str]) -> tuple[Path, ...]:
    excluded = tuple(_paths(root, exclude, optional=True))
    files = []
    for path in _paths(root, sources):
        if not _kept(path, excluded):
            continue
        is_directory = path.is_dir()
        matches = sorted(path.rglob("*")) if is_directory else (path,)
        suffixes = HDL_SUFFIXES if is_directory else _LISTED_HDL_SUFFIXES
        for match in matches:
            resolved = _resolve(match, root if path.is_relative_to(root) else None)
            if (
                resolved.suffix.lower() in suffixes
                and resolved.is_file()
                and _kept(resolved, excluded)
            ):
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
        elif any(char in entry for char in "*?["):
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
