"""Recipe revisions survive public operations and project snapshots."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish, registry_refs
from tests.graph_helpers import Graph
from tests.native_recipes import LocalRecipe
from vectra._internal.conan import registry
from vectra._internal.packages.metadata import InterfaceData
from vectra._internal.packages.references import from_conan_reference
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, Conflict, InvalidPackage, NotFound
from vectra.api.records import Record, Ref


def test_revision_identity_and_snapshots() -> None:
    logical = Ref.from_fields("soc.cpu.rtl.default", "1.0")
    first = Ref.from_fields(**logical.to_dict(), revision="a" * 32)
    second = Ref.from_fields(**logical.to_dict(), revision="b" * 32)
    assert len({logical, first, second}) == 3
    assert sorted((second, logical, first)) == [logical, first, second]
    assert first.without_revision() == logical
    assert str(first) == f"{logical}#{'a' * 32}"
    assert from_conan_reference(str(first) + "%123.0") == first
    record = Record(first, {"generation": 1})
    assert json.loads(json.dumps(record.to_dict()))["ref"] == first.to_dict()
    assert "ref" not in PackageInput(first)._metadata()


@pytest.mark.parametrize("revision", ["", "*", "a#b", "a\nb"])
def test_revision_must_be_a_concrete_token(revision: str) -> None:
    with pytest.raises(InvalidPackage):
        Ref.from_fields("soc.cpu.rtl.default", "1.0", revision=revision)


@pytest.mark.parametrize("operation", ["publish", "graph"])
def test_local_roots_cannot_claim_a_revision(catalog: Catalog, operation: str) -> None:
    local = PackageInput(Ref.from_fields("soc.cpu.rtl.default", "1.0", revision="a" * 32))
    with pytest.raises(InvalidPackage, match="local package root"):
        if operation == "publish":
            publish(catalog, FIXTURE_RECIPE, local)
        else:
            Graph(catalog, local)
    assert registry_refs(catalog) == ()


def test_lockfile_and_graph_keep_old_files_after_new_revision(
    catalog: Catalog, tmp_path: Path
) -> None:
    ref = Ref.from_fields("soc.cpu.rtl.default", "1.0")
    file = tmp_path / "report"
    file.write_text("first")
    first = publish(catalog, FIXTURE_RECIPE, PackageInput(ref, files={"report": file}))
    root = PackageInput(Ref.from_fields("soc.top.rtl.default", "1.0"))
    graph = Graph(catalog, root, dependencies=(ref,))
    lock = graph.create_lockfile(tmp_path / "project.lock")
    contents = lock.read_bytes()
    file.write_text("second")
    second = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(ref, {"generation": 2}, tags=("v2",), files={"report": file}),
        seed=True,
    )
    assert graph.requirements == (first.ref,)
    assert graph.get((ref,))[0].files["report"].read_text() == "first"
    assert Graph(catalog, root, dependencies=(ref,)).requirements == (second.ref,)
    locked = Graph(catalog, root, dependencies=(ref,), lockfile=lock)
    assert locked.requirements == (first.ref,)
    published = publish(
        catalog, FIXTURE_RECIPE, root, dependencies=locked.requirements, lockfile=lock
    )
    assert Graph(catalog, published.ref).dependencies() == (first,)
    assert lock.read_bytes() == contents
    with pytest.raises(CatalogError, match="lockfile"):
        Graph(catalog, root, dependencies=(second.ref,), lockfile=lock)
    with pytest.raises(InvalidPackage, match="Revision"):
        graph.get((second.ref,))


def test_missing_explicit_revision_does_not_fall_back(catalog: Catalog) -> None:
    ref = Ref.from_fields("soc.cpu.rtl.default", "1.0")
    publish(catalog, FIXTURE_RECIPE, PackageInput(ref))
    missing = Ref.from_fields(**ref.to_dict(), revision="a" * 32)
    with pytest.raises(NotFound):
        catalog.get(missing)


def test_external_unpinned_requirements_resolve_independently(
    catalog: Catalog, tmp_path: Path
) -> None:
    leaves = tuple(
        publish(
            catalog,
            FIXTURE_RECIPE,
            PackageInput(Ref.from_fields(f"soc.{name}.rtl.default", "1.0")),
        )
        for name in ("left", "right")
    )
    root = PackageInput(Ref.from_fields("soc.external.rtl.default", "1.0"))
    LocalRecipe(
        root,
        tuple(str(record.ref.without_revision()) for record in leaves),
    ).write(tmp_path)
    catalog._client.upload(
        catalog._client.export_package(tmp_path).root.conanfile.ref.repr_notime()
    )
    assert Graph(catalog, root.ref).dependencies() == leaves


def test_latest_lookup_needs_only_one_registry_query(catalog: Catalog) -> None:
    ref = Ref("cell/1.0")
    publish(catalog, FIXTURE_RECIPE, PackageInput(ref, {"generation": 1}))
    newest = publish(catalog, FIXTURE_RECIPE, PackageInput(ref, {"generation": 2}, tags=("v2",)))
    with patch.object(registry, "list_recipes", wraps=registry.list_recipes) as queries:
        assert catalog.info(ref).ref == newest.ref
    queries.assert_called_once_with(catalog._client, "cell/1.0#latest")


def test_publish_checks_the_exact_older_revision(catalog: Catalog, tmp_path: Path) -> None:
    ref = Ref("reports/1.0")
    output = tmp_path / "summary.txt"
    output.write_text("original")
    old = PackageInput(ref, {"generation": 1}, files={"summary": output})
    first = publish(catalog, FIXTURE_RECIPE, old)
    latest = publish(catalog, FIXTURE_RECIPE, PackageInput(ref, {"generation": 2}, tags=("v2",)))
    output.write_text("replacement")
    with pytest.raises(Conflict, match="different release"):
        publish(catalog, FIXTURE_RECIPE, old)
    assert catalog.info(ref).ref == latest.ref
    assert catalog.get(first.ref).files["summary"].read_text() == "original"


def test_exact_binary_lookup_checks_metadata_only_packages(catalog: Catalog) -> None:
    package = PackageInput(
        Ref("metrics/1.0"), interfaces={"test.metrics": InterfaceData(version="1.0")}
    )
    published = publish(catalog, FIXTURE_RECIPE, package)
    assert published.binary_ref is not None
    assert catalog.get(published.binary_ref).binary_ref == published.binary_ref
    missing = published.binary_ref.rsplit("#", 1)[0] + "#" + "f" * 32
    with pytest.raises(NotFound, match="Missing published binary"):
        catalog.get(missing)
