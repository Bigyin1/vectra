"""Consumer-owned sample payloads used by serialization and resource tests."""

from __future__ import annotations

import json
from collections.abc import Mapping
from enum import Enum
from pathlib import Path

from tests.fixture_git import git_commit
from tests.fixture_publication import create_lockfile
from tests.graph_helpers import Graph
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import JSON, Record, Ref
from vectra._internal.publication import PackageInput
from vectra._internal.rtl.sources.manifest import RtlOptions
from vectra.api.recipes import PackageRecipe

MANUAL_ORDER = RtlOptions(sort_packages=False)


class ProjectTypeId(str, Enum):
    RTL_PROJECT = "test.rtl-project"
    HARDMACRO = "test.hardmacro"


class RunTypeId(str, Enum):
    SYNTHESIS = "test.synthesis-run"
    LINT = "test.lint-run"


def release(
    name: str, version: str = "v1", *, manifest: Mapping[str, JSON] | None = None
) -> Record:
    return Record(
        Ref(f"demo-ip.{name}.release/{version}"),
        {
            "resources": [
                {
                    "provider": "git",
                    "repository_url": "https://example.invalid/rtl.git",
                    "requested_ref": "demo-tag",
                    "resolved_commit": "a" * 40,
                }
            ],
            "type_id": ProjectTypeId.RTL_PROJECT,
            "team_id": "demo",
            "manifest": manifest or {},
        },
        pkg_types=("fixture",),
    )


def run(name: str, *, type_id: str = RunTypeId.SYNTHESIS) -> Record:
    return Record(
        Ref(f"flow.{name}.run/1.0"),
        {"type_id": type_id, "purpose": "synthesis", "details": {"array": [3, 1, 2]}},
        pkg_types=("fixture",),
    )


def content(record: Record) -> Mapping[str, JSON]:
    assert isinstance(record.payload, Mapping)
    return record.payload


def resources(record: Record) -> tuple[JSON, ...]:
    items = content(record)["resources"]
    assert isinstance(items, tuple)
    return items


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
    """Resolve the published root itself through the catalog."""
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
        pkg_types=record.pkg_types,
    )


def rtl_recipe(ref: Ref, fields: str = "") -> str:
    """Write small standalone recipe declarations for inline RTL fixtures."""
    if "track_sources =" not in fields:
        fields = "    track_sources = True\n" + fields
    if "pkg_types =" not in fields:
        fields = "    pkg_types = ('rtl',)\n" + fields
    return (
        "from vectra.api import PackageRecipe\n"
        "\n"
        "class Recipe(PackageRecipe):\n"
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
        git_commit(lockfile.parent, {lockfile.name: lockfile.read_bytes()}, push=True)
    return recipe
