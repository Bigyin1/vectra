"""Consumer-owned sample payloads used by serialization and resource tests."""

from __future__ import annotations

import json
from pathlib import Path

from tests.fixture_git import commit_lockfile
from tests.fixture_publication import create_lockfile
from tests.graph_helpers import Graph
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.recipes import PackageRecipe
from vectra.api.records import Record, Ref


def graph_json(result: Graph) -> str:
    value = {
        "records": [record.to_dict() for record in result.records],
        "dependencies": [
            {"source": source.to_dict(), "target": target.to_dict()}
            for source, target in sorted(result.edges)
        ],
    }
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def resolve_published(catalog: Catalog, ref: Ref, *, lockfile: Path | None = None) -> Graph:
    """Resolve the published root itself through the public API."""
    return Graph(catalog, Ref.from_fields(**ref.to_dict()), lockfile=lockfile)


def local_record(
    record: Record, *, source: Path | None = None, files: dict[str, Path] | None = None
) -> PackageInput:
    """Use fixture metadata as explicit local publication inputs."""
    return PackageInput(
        record.ref.without_revision(),
        record.payload,
        source,
        dict(record.files) if files is None else files,
    )


def rtl_recipe(ref: Ref, fields: str = "") -> str:
    """Write small standalone recipe declarations for inline RTL fixtures."""
    return (
        "from vectra_rtl.recipes import RtlRecipe\n"
        "\n"
        "class Recipe(RtlRecipe):\n"
        f"    name = {ref.package_name!r}\n"
        f"    version = {ref.version!r}\n"
        f"{fields}"
    )


def write_rtl_recipe(directory: Path, ref: Ref, fields: str = "") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "conanfile.py"
    path.write_text(rtl_recipe(ref, fields))
    return path


def locked_recipe(catalog: Catalog, path: Path, *, commit: bool = False) -> PackageRecipe:
    """Prepare a fixture project's lockfile and optionally commit it to its bare origin."""
    recipe = catalog.read_recipe(path)
    lockfile = recipe.lockfile
    create_lockfile(catalog, lockfile.parent)
    if commit:
        commit_lockfile(lockfile)
    return recipe
