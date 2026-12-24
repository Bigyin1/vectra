"""Short names and exact versions work through public package workflows."""

from pathlib import Path

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish, registry_refs
from tests.graph_helpers import Graph
from tests.native_recipes import LocalRecipe
from tests.sandbox import Sandbox
from vectra._internal.errors import Conflict, InvalidPackage
from vectra._internal.packages.records import Record, Ref
from vectra._internal.publication import PackageInput
from vectra.testing import LocalServer


def test_short_name_has_no_representation_fields() -> None:
    ref = Ref.from_fields("shared.std_lib", version="2.0", revision="abc123")
    coordinates = {
        "name": "shared.std_lib",
        "version": "2.0",
        "revision": "abc123",
    }
    assert str(ref) == "shared.std_lib/2.0#abc123"
    assert ref.to_dict() == coordinates
    assert Ref.from_fields(**coordinates) == ref
    assert Record(ref, pkg_types=("fixture",)).to_dict()["ref"] == coordinates
    assert "ref" not in PackageInput(ref, pkg_types=("fixture",))._metadata()


@pytest.mark.conan_remote
def test_project_resolves_and_publishes_the_declared_exact_version(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "sandbox", namespace="shared")
    first = env.publish(env.package(Ref("shared.stdlib/1.0"), files={"rtl.sv": "first"}))
    requirement = first.ref.without_revision()
    record = PackageInput(env.ref("soc"), pkg_types=("fixture",))
    flow = Graph(env.catalog, record, dependencies=(requirement,))
    lock = flow.create_lockfile(tmp_path / "conan.lock")
    env.publish(PackageInput(Ref("shared.stdlib/2.0"), pkg_types=("fixture",)))
    locked = Graph(env.catalog, record, dependencies=(requirement,), lockfile=lock)
    assert locked.requirements == (first.ref,)
    assert env.catalog.get(locked.requirements[0]).files["rtl.sv"].read_text() == "first"
    published = env.publish(record, dependencies=(requirement,), lockfile=lock)
    consumer = env.new_catalog()
    assert Graph(consumer, published.ref).requirements == (first.ref,)
    assert registry_refs(consumer, "shared.stdlib/1.0#*") == (first.ref,)


def _publish_locked_block(env: Sandbox, component: str, version: str) -> Ref:
    library = env.publish(PackageInput(Ref(f"shared.stdlib/{version}"), pkg_types=("fixture",)))
    block = PackageInput(env.ref(component), pkg_types=("fixture",))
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
    soc = PackageInput(env.ref("soc"), pkg_types=("fixture",))
    with pytest.raises(Conflict):
        Graph(consumer, soc, dependencies=(cpu, dma))


@pytest.mark.conan_remote
def test_published_explicit_pin_keeps_its_revision(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    library = PackageInput(Ref("shared.stdlib/1.2"), pkg_types=("fixture",))
    first = env.publish(library)
    macro = env.publish(
        PackageInput(env.ref("macro"), pkg_types=("fixture",)), dependencies=(first.ref,)
    )
    library.payload = {"changed": True}
    second = publish(env.catalog, FIXTURE_RECIPE, library, seed=True)
    assert first.ref != second.ref
    assert Graph(env.new_catalog(), macro.ref).requirements == (first.ref,)


@pytest.mark.conan_remote
def test_graph_rejects_a_native_recipe_with_a_version_range(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "sandbox")
    env.publish(PackageInput(Ref("shared.stdlib/1.2"), pkg_types=("fixture",)))
    folder = tmp_path / "consumer"
    LocalRecipe(
        PackageInput(env.ref("consumer"), pkg_types=("fixture",)), ("shared.stdlib/[>=1 <2]",)
    ).write(folder)
    native = env.catalog._client.export_package(folder)
    ref = Ref(native.root.conanfile.ref.repr_notime())
    with pytest.raises(InvalidPackage, match=r"shared\.stdlib"):
        Graph(env.catalog, ref)
