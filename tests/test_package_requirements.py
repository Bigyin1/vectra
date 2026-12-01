"""Short names and exact versions work through public package workflows."""

import json
from pathlib import Path

import pytest

from vectra._internal.dependency_graph import Graph
from vectra._internal.recipe import LocalRecipe
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.query import SearchQuery
from vectra.api.records import LocalRecord, Record, Ref
from vectra.testing import LocalServer, Sandbox
from vectra.testing.catalog import FIXTURE_RECIPE


def test_short_name_has_no_representation_fields() -> None:
    ref = Ref.from_fields("shared", "std_lib", version="2.0", revision="abc123")
    coordinates = {
        "namespace": "shared",
        "component": "std_lib",
        "version": "2.0",
        "revision": "abc123",
    }
    assert str(ref) == "shared.std_lib/2.0#abc123"
    assert ref.team is None and ref.type is None
    assert ref.to_dict() == coordinates
    assert Ref.from_fields(**coordinates) == ref
    assert Record(ref).to_dict()["ref"] == coordinates
    assert json.loads(LocalRecord(ref).to_json())["ref"] == ref.without_revision().to_dict()
    with pytest.raises(InvalidPackage, match="both team and type"):
        Ref.from_fields("shared", "std_lib", team="rtl", version="2.0")


@pytest.mark.conan_remote
def test_project_resolves_and_publishes_the_declared_exact_version(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "sandbox", namespace="shared")
    first = env.publish(env.package(Ref("shared.stdlib/1.0"), files={"rtl.sv": "first"}))
    requirement = first.ref.without_revision()
    record = LocalRecord(env.ref("soc"))
    flow = Graph(env.catalog, record, dependencies=(requirement,))
    lock = flow.create_lockfile(tmp_path / "conan.lock")
    env.publish(LocalRecord(Ref("shared.stdlib/2.0")))
    locked = Graph(env.catalog, record, dependencies=(requirement,), lockfile=lock)
    assert locked.lockfile == lock and locked.requirements == (first.ref,)
    assert locked.get()[0].files["rtl.sv"].read_text() == "first"
    published = env.publish(record, dependencies=(requirement,), lockfile=lock)
    consumer = env.new_catalog()
    assert Graph(consumer, published.ref).requirements == (first.ref,)
    assert consumer.search_refs(SearchQuery(component="stdlib", version="1.0")) == (first.ref,)


def _publish_locked_block(env: Sandbox, component: str, version: str) -> Ref:
    library = env.publish(LocalRecord(Ref(f"shared.stdlib/{version}")))
    block = LocalRecord(env.ref(component))
    graph = Graph(env.catalog, block, dependencies=(library.ref.without_revision(),))
    assert graph.requirements == (library.ref,)
    return env.publish(block, dependencies=(library.ref.without_revision(),)).ref


@pytest.mark.conan_remote
def test_soc_reports_conflicting_exact_versions_from_two_blocks(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    cpu = _publish_locked_block(env, "cpu", "1.2")
    dma = _publish_locked_block(env, "dma", "1.3")
    consumer = env.new_catalog()
    soc = LocalRecord(env.ref("soc"))
    with pytest.raises(Conflict):
        Graph(consumer, soc, dependencies=(cpu, dma))


@pytest.mark.conan_remote
def test_published_explicit_pin_keeps_its_revision(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    library = LocalRecord(Ref("shared.stdlib/1.2"))
    first = env.publish(library)
    macro = env.publish(LocalRecord(env.ref("macro")), dependencies=(first.ref,))
    library.payload = {"changed": True}
    second = env.publish(library)
    assert first.ref != second.ref
    assert Graph(env.new_catalog(), macro.ref).requirements == (first.ref,)


@pytest.mark.conan_remote
def test_legacy_recipe_with_a_range_is_rejected_by_core_ref_graph(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "sandbox")
    env.publish(LocalRecord(Ref("shared.stdlib/1.2")))
    folder = tmp_path / "legacy"
    LocalRecipe(
        LocalRecord(env.ref("legacy")), ("shared.stdlib/[>=1 <2]",), recipe_file=FIXTURE_RECIPE
    ).write(folder)
    native = env.catalog._client.export_package(folder)
    ref = Ref(native.root.conanfile.ref.repr_notime())
    with pytest.raises(InvalidPackage, match=r"shared\.stdlib"):
        Graph(env.catalog, ref)
