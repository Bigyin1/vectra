"""Source directories and mutually exclusive RTL configurations per component."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field
from typing_extensions import Self

from ..api.errors import InvalidPackage
from .rtl import SOURCES_MANIFEST, Name

HDL_SUFFIXES = {".sv", ".v"}


class Variant(BaseModel):
    """Additional inputs and variant requests on direct Conan dependencies."""

    model_config = ConfigDict(extra="forbid", strict=True)

    sources: list[Name] = Field(default_factory=list)
    defines: list[Name] = Field(default_factory=list)
    incdirs: list[Name] = Field(default_factory=list)
    dependency_variants: dict[Name, Name] = Field(default_factory=dict)


class Sources(Variant):
    """Describe the candidate sources of a component and its named variants."""

    model_config = ConfigDict(
        title="Vectra RTL sources",
        json_schema_extra={"$schema": "https://json-schema.org/draft/2020-12/schema"},
    )

    exclude: list[Name] = Field(default_factory=list)
    variants: dict[Name, Variant] = Field(default_factory=dict)
    default_variant: Name | None = None
    testbenches: list[Name] = Field(default_factory=list)

    @classmethod
    def load(cls, root: Path, *, manifest_path: Path | None = None) -> Self:
        path = root / SOURCES_MANIFEST if manifest_path is None else manifest_path
        if manifest_path is None and not path.exists():
            return cls(sources=["rtl" if (root / "rtl").is_dir() else "."])
        if not path.resolve().is_relative_to(root):
            raise InvalidPackage(f"Source manifest escapes the source tree: {path}")
        try:
            manifest = cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, yaml.YAMLError) as error:
            raise InvalidPackage(f"Invalid source manifest {path}: {error}") from error
        if manifest.default_variant is not None:
            manifest.select(manifest.default_variant, path)
        return manifest

    def select(self, variant: str | None, description: object) -> Variant:
        """Combine base settings with a selected variant or the component default."""
        name = self.default_variant if variant is None else variant
        if name is None:
            if self.variants:
                raise InvalidPackage(f"Select an RTL variant in {description}")
            return self
        if name not in self.variants:
            raise InvalidPackage(f"Unknown RTL variant {name!r} in {description}")
        selected = self.variants[name]
        return Variant(
            sources=self.sources + selected.sources,
            defines=self.defines + selected.defines,
            incdirs=self.incdirs + selected.incdirs,
            dependency_variants=self.dependency_variants | selected.dependency_variants,
        )


def source_files(root: Path, sources: Iterable[str], exclude: Iterable[str]) -> tuple[Path, ...]:
    """Expand files, directories and globs to HDL paths in stable order."""
    ignore = tuple(_paths(root, exclude, optional=True))
    files = []
    for path in _paths(root, sources):
        matches = sorted(path.rglob("*")) if path.is_dir() else (path,)
        for match in matches:
            resolved = _resolve(match, root if path.is_relative_to(root) else None)
            if _hdl_source(resolved, ignore):
                files.append(resolved)
    return tuple(dict.fromkeys(files))


def _hdl_source(path: Path, ignore: tuple[Path, ...]) -> bool:
    return (
        path.suffix.lower() in HDL_SUFFIXES
        and ".git" not in path.parts
        and path.is_file()
        and not any(path.is_relative_to(parent) for parent in ignore)
    )


def include_dirs(root: Path, incdirs: Iterable[str]) -> tuple[Path, ...]:
    """Expand include directories, adding conventional directories when they exist."""
    directories = list(_paths(root, incdirs))
    if any(not path.is_dir() for path in directories):
        raise InvalidPackage(f"Include paths must be directories in {root}")
    directories.extend(path for path in (root / "include", root / "rtl/include") if path.is_dir())
    return tuple(dict.fromkeys(directories))


def _paths(root: Path, entries: Iterable[str], *, optional: bool = False) -> Iterable[Path]:
    for entry in entries:
        path = Path(entry)
        base = Path(path.anchor) if path.is_absolute() else root
        if any(char in entry for char in "*?["):
            matches = sorted(base.glob(str(path.relative_to(base) if path.is_absolute() else path)))
        else:
            target = base / path
            if not target.exists() and not optional:
                raise InvalidPackage(f"Missing source path in {root / SOURCES_MANIFEST}: {target}")
            matches = [target] if target.exists() else []
        yield from (_resolve(match, None if path.is_absolute() else root) for match in matches)


def _resolve(path: Path, root: Path | None) -> Path:
    resolved = path.resolve()
    if root is not None and not resolved.is_relative_to(root):
        raise InvalidPackage(f"Source path escapes the source tree {root}: {path}")
    return resolved
