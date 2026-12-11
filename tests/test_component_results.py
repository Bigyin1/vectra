"""Resolve a component's published results from its exact primary revision."""

from pathlib import Path

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_git import git_commit, git_repository, git_upstream
from tests.fixture_publication import export_recipe, publish, registry_refs
from tests.graph_helpers import Graph
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.native_recipes import LocalRecipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.publication import PackageInput
from vectra.api.errors import Conflict, InvalidPackage, NotFound
from vectra.api.recipes import PackageRecipe
from vectra.api.records import ComponentKind, Ref
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer

pytestmark = pytest.mark.conan_remote

_CPU = Ref("demo.cpu/1.0")
_NETLIST = Ref("demo.cpu.be.netlist/1.0")


@pytest.fixture
def env(conan_server: LocalServer, tmp_path: Path) -> Sandbox:
    return Sandbox(conan_server, tmp_path / "lineage", namespace="demo")


def _stage_recipe(
    env: Sandbox,
    directory: str,
    ref: Ref,
    *,
    upstream: dict[str, Ref],
    requires: tuple[Ref, ...] = (),
) -> PackageRecipe:
    recipe = env.root / directory / "conanfile.py"
    recipe.parent.mkdir(parents=True)
    (recipe.parent / "stage.txt").write_text(directory)
    upstream_refs = {name: str(parent) for name, parent in upstream.items()}
    dependencies = tuple(map(str, requires))
    recipe.write_text(
        "from vectra.api.recipes import PackageRecipe\n\n"
        "class Stage(PackageRecipe):\n"
        f"    name = {ref.package_name!r}\n"
        f"    upstream = {upstream_refs!r}\n"
        f"    requires_packages = {dependencies!r}\n"
        "    artifacts = {'stage.txt': 'stage.txt'}\n"
    )
    return locked_recipe(env.catalog, recipe)


def test_primary_serves_its_own_result_with_only_its_archive_downloaded(env: Sandbox) -> None:
    tech = env.package(Ref("demo.techlib.tech.library/1.0"), files={"tech.lef": "technology"})
    tech.component_kind = ComponentKind.TECHLIB
    library = env.publish(tech)
    memory = env.package(Ref("demo.sram-256x32.mem.result/1.0"), files={"memory.gds": "layout"})
    memory.component_kind = ComponentKind.COMPILED_MEMORY
    published = env.publish(memory, dependencies=(library.ref,))

    consumer = env.new_catalog()
    with trace_operations() as trace:
        result = consumer.get_result(published.ref, published.ref)

    assert result.ref == result.primary_ref == published.ref
    assert result.component_kind is ComponentKind.COMPILED_MEMORY
    assert result.files["memory.gds"].read_text() == "layout"
    assert trace.package_downloads == 1
    assert trace.source_clones == 0
    with pytest.raises(NotFound):
        consumer.get_result(published.ref, Ref("demo.sram-256x32.be.netlist/1.0"))


def test_components_can_release_a_new_version_and_add_stages_later(env: Sandbox) -> None:
    first = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    old_result = _stage_recipe(env, "old-synth", _NETLIST, upstream={"rtl": _CPU}).publish(
        env.catalog
    )
    consumer = env.new_catalog()
    route_ref = Ref("demo.cpu.be.result/1.0")
    assert consumer.get_result(first.ref, _NETLIST).ref == old_result.ref
    with pytest.raises(NotFound):
        consumer.get_result(first.ref, route_ref)
    route = _stage_recipe(env, "route", route_ref, upstream={"synth": old_result.ref})
    layout = env.root / "route" / "cpu.gds"
    layout.write_text("GDS layout")
    route.publish(env.catalog, files={"cpu.gds": layout})
    fetched = consumer.get_result(first.ref, route_ref)
    assert fetched.files["cpu.gds"].read_text() == "GDS layout"

    assert env.catalog.get(_CPU).ref == first.ref
    second = env.publish(
        PackageInput(Ref("demo.cpu/2.0"), {"edition": 2}, component_kind=ComponentKind.HARD_MACRO)
    )
    new_ref = Ref("demo.cpu.be.netlist/2.0")
    new_result = _stage_recipe(env, "new-synth", new_ref, upstream={"rtl": second.ref})
    assert (
        consumer.get_result(second.ref, new_result.publish(env.catalog).ref).primary_ref
        == second.ref
    )
    assert consumer.get_result(first.ref, _NETLIST).files["stage.txt"].read_text() == "old-synth"


def test_rtl_revisions_keep_dft_and_backend_bound_to_their_original_rtl(env: Sandbox) -> None:  # noqa: PLR0914 - Compare two source revisions and their stage results.
    root = env.root / "rtl"
    path = write_rtl_recipe(root, _CPU, "    component_kind = ComponentKind.HARD_MACRO\n")
    original = "module cpu; endmodule\n"
    updated = "module cpu; wire changed; endmodule\n"
    git_repository(
        root,
        {
            path.name: path.read_text(),
            "cpu.sv": original,
            "sources.yaml": "filesets: {rtl: {add: [cpu.sv]}}\n"
            "targets: {default: {filesets: [rtl], tops: [cpu]}}\n",
        },
    )
    git_upstream(root, env.root / "rtl.git")
    rtl = locked_recipe(env.catalog, path, commit=True)
    first = rtl.publish(env.catalog)
    dft = Ref("demo.cpu.dft.insert/1.0")
    insertion = _stage_recipe(env, "insertion", dft, upstream={"rtl": _CPU})
    old_dft = insertion.publish(env.catalog)
    old_be = _stage_recipe(env, "synth", _NETLIST, upstream={"dft": dft}).publish(env.catalog)

    git_commit(root, {"cpu.sv": updated}, push=True)
    second = rtl.publish(env.catalog)
    consumer = env.new_catalog()
    assert first.ref != second.ref
    assert set(registry_refs(consumer, f"{_CPU}#*")) == {first.ref, second.ref}
    for reference, contents in ((first.ref, original), (_CPU, updated)):
        fetched = consumer.get_with_sources(reference)
        assert fetched.source is not None
        assert (fetched.source / "cpu.sv").read_text() == contents
    assert consumer.info(_CPU).ref == second.ref
    assert consumer.get_result(first.ref, _CPU).ref == first.ref
    assert insertion.dependency_packages(consumer)[_CPU].ref == first.ref
    for stage in (old_dft, old_be):
        logical = stage.ref.without_revision()
        assert consumer.get_result(first.ref, logical).ref == stage.ref
        with pytest.raises(InvalidPackage, match="does not belong"):
            consumer.get_result(second.ref, logical)

    with pytest.raises(Conflict, match="already published"):
        _stage_recipe(env, "new-insertion", dft, upstream={"rtl": second.ref}).publish(env.catalog)


def test_upstream_stages_share_one_primary_despite_other_component_dependencies(
    env: Sandbox,
) -> None:
    library = env.publish(
        PackageInput(Ref("demo.techlib.tech.library/1.0"), component_kind=ComponentKind.TECHLIB)
    )
    main = env.publish(
        PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO), dependencies=(library.ref,)
    )
    scripts = env.publish(PackageInput(Ref("demo.backend-scripts/1.0")))
    netlist = _stage_recipe(env, "synth", _NETLIST, upstream={"rtl": main.ref}).publish(env.catalog)
    scan_ref = Ref("demo.cpu.dft.scan/1.0")
    scan = _stage_recipe(env, "scan", scan_ref, upstream={"synth": netlist.ref}).publish(
        env.catalog
    )
    route = _stage_recipe(
        env,
        "route",
        Ref("demo.cpu.be.result/1.0"),
        upstream={"synth": netlist.ref, "scan": scan.ref},
        requires=(scripts.ref,),
    ).publish(env.catalog)
    consumer = env.new_catalog()

    result = consumer.get_result(main.ref, route.ref.without_revision())

    assert result.ref == route.ref
    assert result.primary_ref == main.ref
    assert result.component_kind is ComponentKind.HARD_MACRO
    assert consumer.info(main.ref).primary_ref == main.ref
    with pytest.raises(NotFound):
        consumer.get_result(library.ref, Ref("demo.techlib.be.result/1.0"))


def test_ordinary_dependency_is_not_component_lineage(env: Sandbox) -> None:
    main = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    unrelated = env.publish(PackageInput(_NETLIST), dependencies=(main.ref,))
    consumer = env.new_catalog()

    assert consumer.info(unrelated.ref).primary_ref is None
    with pytest.raises(InvalidPackage, match="does not belong"):
        consumer.get_result(main.ref, _NETLIST)
    with pytest.raises(InvalidPackage):
        consumer.get_result(unrelated.ref, _NETLIST)
    with pytest.raises(InvalidPackage):
        consumer.get_result(_CPU, _NETLIST)


def test_stage_publication_pins_private_inputs(env: Sandbox) -> None:
    primary = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    scripts = Ref("demo.backend-scripts/1.0")
    original = env.publish(PackageInput(scripts, {"edition": 1}))
    recipe = _stage_recipe(
        env, "synth", _NETLIST, upstream={"rtl": primary.ref}, requires=(scripts,)
    )
    assert recipe.dependency_packages(env.catalog)[scripts].ref == original.ref
    newer = publish(env.catalog, FIXTURE_RECIPE, PackageInput(scripts, {"edition": 2}), seed=True)

    with pytest.raises(InvalidPackage, match="disagrees with locked"):
        recipe.publish(env.catalog, dependencies=(primary.ref, newer.ref))
    with pytest.raises(InvalidPackage, match="must publish its declared dependencies"):
        recipe.publish(env.catalog, dependencies=(primary.ref,))
    result = recipe.publish(env.catalog)

    assert set(Graph(env.new_catalog(), result.ref).requirements) == {primary.ref, original.ref}


def test_stage_publication_allows_retry_and_rejects_a_different_result(env: Sandbox) -> None:
    main = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    recipe = _stage_recipe(env, "synth", _NETLIST, upstream={"rtl": main.ref})
    first = recipe.publish(env.catalog)
    other = env.new_catalog()
    assert recipe.publish(other).ref == first.ref

    recipe._declared_files()["stage.txt"].write_text("different result")
    with trace_operations() as trace, pytest.raises(Conflict, match="already published"):
        recipe.publish(other)
    assert not any(command[0] == "upload" for command in trace.commands)

    consumer = env.new_catalog()
    assert registry_refs(consumer, "*.be.netlist/*#*") == (first.ref,)
    result = consumer.get_result(main.ref, _NETLIST)
    assert result.ref == first.ref
    assert result.files["stage.txt"].read_text() == "synth"
    with pytest.raises(InvalidPackage):
        consumer.get_result(first.ref, _NETLIST)


def test_reader_rejects_ambiguous_results_already_in_registry(env: Sandbox) -> None:
    main = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    recipe = _stage_recipe(env, "synth", _NETLIST, upstream={"rtl": main.ref})
    first = recipe.publish(env.catalog)
    duplicate = env.package(_NETLIST, files={"stage.txt": "duplicate"})
    duplicate.component_kind = ComponentKind.HARD_MACRO
    duplicate.primary_ref = main.ref
    second = publish(env.catalog, FIXTURE_RECIPE, duplicate, dependencies=(main.ref,), seed=True)
    assert first.ref != second.ref

    reader = env.new_catalog()
    with (
        trace_operations() as trace,
        pytest.raises(Conflict, match="Multiple published recipe revisions"),
    ):
        reader.get_result(main.ref, _NETLIST)
    assert trace.package_downloads == 0
    assert reader.get_result(main.ref, first.ref).files["stage.txt"].read_text() == "synth"


@pytest.mark.parametrize("mix_inputs", [False, True])
def test_publication_rejects_an_upstream_from_another_component(
    env: Sandbox, *, mix_inputs: bool
) -> None:
    cpu = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    dma = env.publish(PackageInput(Ref("demo.dma/1.0"), component_kind=ComponentKind.HARD_MACRO))
    upstream = {"dma": dma.ref}
    if mix_inputs:
        upstream["cpu"] = cpu.ref
    recipe = _stage_recipe(env, "synth", _NETLIST, upstream=upstream)

    with pytest.raises(InvalidPackage):
        recipe.publish(env.catalog)

    assert not registry_refs(env.catalog, "demo.cpu.be.netlist/*#*")


@pytest.mark.parametrize("downstream", [False, True])
def test_publication_requires_immutable_inputs_even_with_an_exact_revision(
    env: Sandbox, monkeypatch: pytest.MonkeyPatch, *, downstream: bool
) -> None:
    primary = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    if downstream:
        recipe = _stage_recipe(env, "synth", _NETLIST, upstream={"rtl": primary.ref})
    else:
        consumer = write_rtl_recipe(
            env.root / "consumer",
            Ref("demo.consumer/1.0"),
            f"    track_sources = False\n    requires_packages = ({str(primary.ref)!r},)\n",
        )
        recipe = locked_recipe(env.catalog, consumer)
    working = write_rtl_recipe(env.root / "working", _CPU)
    workspace = Workspace(env.catalog, env.root / "workspace/conanws.yml")
    workspace.add(working.parent)
    monkeypatch.chdir(workspace.path.parent)

    selected = recipe.dependency_packages(env.catalog)[primary.ref]
    assert selected.is_editable and selected.ref == primary.ref
    with pytest.raises(InvalidPackage, match="Publication cannot use editable input"):
        recipe.publish(env.catalog)


def test_publication_rejects_an_editable_transitive_input(
    env: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    technology = Ref("demo.techlib.tech.library/1.0")
    library = env.publish(PackageInput(technology, component_kind=ComponentKind.TECHLIB))
    primary = env.publish(
        PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO), dependencies=(library.ref,)
    )
    recipe = _stage_recipe(env, "synth", _NETLIST, upstream={"rtl": primary.ref})
    working = write_rtl_recipe(env.root / "technology", technology)
    workspace = Workspace(env.catalog, env.root / "workspace/conanws.yml")
    workspace.add(working.parent)
    monkeypatch.chdir(workspace.path.parent)

    with pytest.raises(InvalidPackage, match=r"Publication cannot use editable input .*techlib"):
        recipe.publish(env.catalog)


def test_exact_result_lookup_never_returns_an_editable_package(
    env: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    coordinates = Ref("demo.sram.mem.result/1.0")
    release = env.package(coordinates, files={"result.txt": "published"})
    release.component_kind = ComponentKind.COMPILED_MEMORY
    published = env.publish(release)
    working = write_rtl_recipe(
        env.root / "working",
        coordinates,
        "    artifacts = {'result.txt': 'result.txt'}\n",
    )
    (working.parent / "result.txt").write_text("editable")
    workspace = Workspace(env.catalog, env.root / "workspace/conanws.yml")
    workspace.add(working.parent)
    monkeypatch.chdir(workspace.path.parent)

    assert env.catalog.get(published.ref).files["result.txt"].read_text() == "editable"
    assert (
        env.catalog.get_result(published.ref, published.ref).files["result.txt"].read_text()
        == "published"
    )


def test_result_recipe_requires_a_published_binary(env: Sandbox) -> None:
    primary = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    path = env.root / "recipe-only"
    result = env.package(_NETLIST, files={"stage.txt": "netlist"})
    result.primary_ref = primary.ref
    result.component_kind = primary.component_kind
    LocalRecipe(result, (str(primary.ref),)).write(path)
    env.catalog._client.upload(export_recipe(env.catalog, path))
    with pytest.raises(NotFound, match="No published binary"):
        env.new_catalog().get_result(primary.ref, _NETLIST)


def test_external_result_verifies_binary_identity_without_fetching_archive(env: Sandbox) -> None:
    primary = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    result_ref = Ref("demo.cpu.be.result/1.0")
    layout = env.root / "shared" / "cpu.gds"
    local_result = PackageInput(
        result_ref,
        files={"gds": layout},
        external_names=frozenset({"gds"}),
        component_kind=ComponentKind.HARD_MACRO,
        primary_ref=primary.ref,
    )
    env.publish(local_result, dependencies=(primary.ref,))
    with trace_operations() as trace:
        result = env.new_catalog().get_result(primary.ref, result_ref)
    assert result.files == {"gds": layout}
    assert result.binary_ref is not None
    assert trace.package_downloads == 0


def test_direct_lookup_rejects_multiple_binaries_for_one_recipe(env: Sandbox) -> None:
    primary = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    result = env.package(_NETLIST, files={"netlist": "first"})
    result.primary_ref = primary.ref
    result.component_kind = primary.component_kind
    first = env.publish(result, dependencies=(primary.ref,))
    result.files["netlist"].write_text("another binary")
    second = publish(env.catalog, FIXTURE_RECIPE, result, dependencies=(primary.ref,), seed=True)
    assert first.ref == second.ref
    assert first.binary_ref != second.binary_ref
    with pytest.raises(Conflict, match="Multiple published binaries"):
        env.new_catalog().get_result(primary.ref, _NETLIST)
