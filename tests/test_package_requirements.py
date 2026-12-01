"""Short names and exact versions work through public package workflows."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from coreref._internal.dependency_graph import Graph
from coreref._internal.recipe import LocalRecipe
from coreref.api.errors import Conflict, InvalidPackage
from coreref.api.query import SearchQuery
from coreref.api.records import LocalRecord, Record, Ref
from coreref.testing import LocalServer, Sandbox
from coreref.tools.cli import create_deps_app
from coreref.tools.manifest import ManifestFile


def test_short_name_has_no_representation_fields() -> None:
    ref = Ref.from_fields("shared", "std_lib", version="2.0", revision="abc123")
    coordinates = {
        "namespace": "shared",
        "component": "std_lib",
        "version": "2.0",
        "revision": "abc123",
    }
    assert str(ref) == "shared.std_lib/2.0#abc123"
    assert ref.view is None and ref.type is None
    assert ref.to_dict() == coordinates
    assert Ref.from_fields(**coordinates) == ref
    assert Record(ref).to_dict()["ref"] == coordinates
    assert json.loads(LocalRecord(ref).to_json())["ref"] == ref.without_revision().to_dict()
    with pytest.raises(InvalidPackage, match="both view and type"):
        Ref.from_fields("shared", "std_lib", view="rtl", version="2.0")


@pytest.mark.conan_remote
def test_project_resolves_and_publishes_the_declared_exact_version(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "sandbox", namespace="shared")
    first = env.publish(env.package(Ref("shared.stdlib/1.0"), files={"rtl.sv": "first"}))
    requirement = first.ref.without_revision()
    project = env.project(env.ref("soc"), dependencies=(requirement,))
    project = ManifestFile(project.path)
    assert project.dependencies == (requirement,)
    lock = project.create_lockfile(env.catalog)
    env.publish(LocalRecord(Ref("shared.stdlib/2.0")))
    assert project._resolve(env.catalog, update=True).requirements == (first.ref,)
    locked = project._resolve(env.catalog)
    assert locked.lockfile == lock and locked.requirements == (first.ref,)
    assert locked.get()[0].files["rtl.sv"].read_text() == "first"
    project.record.source = None
    project.record.files["manifest.yml"] = project.path
    published = env.publish(project.record, dependencies=project.dependencies, lockfile=lock)
    consumer = env.new_catalog()
    graph = Graph(consumer, published.ref)
    assert graph.requirements == (first.ref,)
    assert (
        graph.get((published.ref,))[0].files["manifest.yml"].read_bytes()
        == project.path.read_bytes()
    )
    assert consumer.search_refs(SearchQuery(component="stdlib", version="1.0")) == (first.ref,)


def _publish_locked_block(env: Sandbox, component: str, version: str) -> Ref:
    library = env.publish(LocalRecord(Ref(f"shared.stdlib/{version}")))
    block = env.project(env.ref(component), dependencies=(library.ref.without_revision(),))
    block.record.source = None
    block.create_lockfile(env.catalog)
    graph = block._resolve(env.catalog)
    assert graph.requirements == (library.ref,)
    return graph._publish().ref


@pytest.mark.conan_remote
def test_soc_reports_conflicting_exact_versions_from_two_blocks(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    cpu = _publish_locked_block(env, "cpu", "1.2")
    dma = _publish_locked_block(env, "dma", "1.3")
    consumer = env.new_catalog()
    soc = env.project(env.ref("soc"), dependencies=(cpu, dma))
    with pytest.raises(Conflict):
        soc.create_lockfile(consumer)
    assert not soc.lockfile.exists()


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
    LocalRecipe(LocalRecord(env.ref("legacy")), ("shared.stdlib/[>=1 <2]",)).write(folder)
    native = env.catalog._client.export_package(folder)
    ref = Ref(native.root.conanfile.ref.repr_notime())
    with pytest.raises(InvalidPackage, match=r"shared\.stdlib"):
        Graph(env.catalog, ref)


def test_dependency_cli_requires_an_exact_version_without_conan(tmp_path: Path) -> None:
    project = ManifestFile.create(Ref("demo.soc.rtl.default/1.0"), tmp_path / "manifest.yml")
    app = create_deps_app(catalog_factory=lambda: pytest.fail("Unexpected Conan client"))
    runner = CliRunner()
    ranged = runner.invoke(app, ["add", "pdk.techlib-n5/[>=1.0 <2.0]", "--file", str(project.path)])
    assert ranged.exit_code == 1, ranged.output
    assert ManifestFile(project.path).dependencies == ()
    value = "pdk.techlib-n5/1.0"
    added = runner.invoke(app, ["add", value, "--file", str(project.path)])
    assert added.exit_code == 0, added.output
    assert ManifestFile(project.path).dependencies == (Ref(value),)
    removed = runner.invoke(app, ["remove", value, "--file", str(project.path)])
    assert removed.exit_code == 0, removed.output
    assert ManifestFile(project.path).dependencies == ()
