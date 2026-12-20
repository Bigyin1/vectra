"""Use the resolved Conan layout and the published package format for local runs."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, cast

from ...api.errors import InvalidPackage
from ...api.records import JSON
from ..conan.types import NativePackage
from ..files import atomic_write
from ..packages.metadata import PackageMetadata

if TYPE_CHECKING:
    from ...api.recipes import StageRecipe
    from ..publication.inputs import PackageInput

log = logging.getLogger(__name__)


def result_directory(package: NativePackage) -> Path:
    """Graph info evaluates layout() but does not set an absolute build_folder."""
    if package.recipe_folder is None:
        raise InvalidPackage(f"Missing recipe directory for {package.ref}")
    if not package.folders.build:
        raise InvalidPackage(f"Missing build folder for {package.ref}. Call super().layout()")
    root = Path(package.recipe_folder) / (package.folders.root or ".")
    return root / package.folders.build


def _inputs(package: NativePackage) -> dict[str, str]:
    # The producer's package_id deliberately excludes its requirements.
    return {
        item.ref.repr_notime(): item.pref.package_id
        for item in package.dependencies.direct_host.values()
    }


def save_result(package: NativePackage, stage: str, record: PackageInput) -> None:
    """Commit a prepared package with relocatable paths after a successful run."""
    root = result_directory(package)
    path = root / "result.json"
    try:
        snapshot = {
            "ref": str(record.ref),
            "stage": stage,
            "package_id": package.pref.package_id,
            "inputs": _inputs(package),
            "vectra": record._metadata(),
            "files": {
                name: os.path.relpath(file.expanduser(), root)
                for name, file in record._packaged_files.items()
            },
        }
        atomic_write(path, json.dumps(snapshot, indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError) as error:
        raise InvalidPackage(
            f"Cannot save local result for {record.ref} at {path}: {error}"
        ) from error
    log.info("Saved local result for %s at %s", record.ref, path)


def editable_data(package: NativePackage) -> Mapping[str, object]:
    """Reuse the active recipe and overlay only the outputs of the matching run."""
    from ...api.recipes import StageRecipe

    data = package.conan_data or {}
    if not isinstance(package, StageRecipe) or package.stage.run is None:
        return data
    path = result_directory(package) / "result.json"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return data
    except OSError as error:
        raise InvalidPackage(f"Cannot read local result at {path}: {error}") from error
    try:
        saved = json.loads(raw)
        _check_producer(saved, package)
        metadata = _check_metadata(saved["vectra"], package)
        files = _paths(path.parent, saved["files"], metadata)
    except (OSError, ValueError, KeyError, TypeError, InvalidPackage) as error:
        raise InvalidPackage(
            f"Cannot use local result for {package.ref} at {path}: {error}. "
            f"Run stage '{package.stage.name}' again in {package.recipe_folder}"
        ) from error
    log.info("Using local result for %s from %s", package.ref, path)
    return {**data, "vectra": saved["vectra"], "files": files}


def _check_producer(saved: dict[str, object], recipe: StageRecipe) -> None:
    if saved["ref"] != str(recipe._package_ref) or saved["stage"] != recipe.stage.name:
        raise InvalidPackage(f"Result belongs to {saved['ref']} ({saved['stage']})")
    if saved["package_id"] != recipe.pref.package_id:
        raise InvalidPackage("Conan package ID changed")
    if saved["inputs"] != (inputs := _inputs(recipe)):
        raise InvalidPackage(f"Inputs changed from {saved['inputs']} to {inputs}")


def _check_metadata(stored: dict[str, JSON], recipe: StageRecipe) -> PackageMetadata:
    metadata = PackageMetadata.model_validate(stored)
    metadata.validate_for(recipe._package_ref)
    if metadata.schema_version != recipe.stage._schema_version():
        raise InvalidPackage(f"Result schema changed from {metadata.schema_version}")
    declared = cast(dict[str, JSON], (recipe.conan_data or {})["vectra"])
    if _declaration(stored) != _declaration(declared):
        raise InvalidPackage("Stage declaration changed")
    recipe.stage.result._validate_metadata(recipe.stage.name, stored["payload"])
    return metadata


def _declaration(metadata: dict[str, JSON]) -> dict[str, JSON]:
    outputs = {"files", "external_files", "payload", "selected_stages"}
    return {key: value for key, value in metadata.items() if key not in outputs}


def _paths(root: Path, paths: dict[str, str], metadata: PackageMetadata) -> dict[str, str]:
    if not isinstance(paths, dict) or set(paths) != set(metadata.files):
        raise InvalidPackage("Local files differ from the package manifest")
    files = {}
    for name, relative in paths.items():
        if Path(relative).is_absolute():
            raise InvalidPackage(f"Expected a relative path for {name}")
        path = root / relative
        if not path.is_file():
            raise InvalidPackage(f"Output {name!r} is not a regular file: {path}")
        files[name] = str(path)
    return files
