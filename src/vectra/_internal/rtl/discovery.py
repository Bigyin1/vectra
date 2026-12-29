"""Locate source manifests without parsing them or expanding file sets."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from ..errors import InvalidPackage

if TYPE_CHECKING:
    from ..publication.inputs import PackageInput

SOURCES_MANIFEST = "sources.yaml"
PACKAGED_SOURCES_MANIFEST = f"rtl/{SOURCES_MANIFEST}"


def local_manifest(root: Path) -> Path:
    """Prefer the recipe directory. Packaged model projects can use rtl/."""
    path = root / SOURCES_MANIFEST
    packaged = root / PACKAGED_SOURCES_MANIFEST
    if path.is_file() or (packaged.parent / "conanfile.py").is_file():
        return path
    return packaged if packaged.is_file() else path


def packaged_manifest(files: Mapping[str, Path]) -> Path | None:
    return files.get(SOURCES_MANIFEST) or files.get(PACKAGED_SOURCES_MANIFEST)


def has_sources_yaml(record: PackageInput) -> bool:
    """Expose the presence of a source list without requiring a checkout on the reader."""
    return packaged_manifest(record.files) is not None or (
        record.source is not None and local_manifest(record.source).is_file()
    )


def _check_destination(record: PackageInput, root: Path) -> None:
    for name in (SOURCES_MANIFEST, PACKAGED_SOURCES_MANIFEST):
        if name in record.external_names:
            raise InvalidPackage(f"{name} must be included in the Conan package")
        if name in record.files and record.files[name].resolve() != (root / name).resolve():
            raise InvalidPackage(f"Publication must use the declared {name}")


def include_manifest(
    record: PackageInput, root: Path, *, track_sources: bool | None, editable: bool
) -> None:
    """Keep the manifest with the files it describes."""
    path = local_manifest(root)
    if track_sources is not None and not isinstance(track_sources, bool):
        raise InvalidPackage(f"{record.ref}: track_sources must be True or False")
    if track_sources is None and path.is_file() and not editable:
        raise InvalidPackage(f"{record.ref}: set track_sources = True or False to publish {path}")
    if track_sources:
        return
    _check_destination(record, root)
    if path.is_file():
        if not path.resolve().is_relative_to(root.resolve()):
            raise InvalidPackage(f"Source manifest escapes the source tree: {path}")
        record.files[path.relative_to(root).as_posix()] = path
