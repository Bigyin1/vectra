"""Resolve a component's published results from its exact primary revision."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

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
from vectra.api.errors import CatalogError, Conflict, InvalidPackage, NotFound
from vectra.api.recipes import ComponentRecipe, StageRecipe
from vectra.api.records import ComponentKind, Ref
from vectra.api.stages import ComponentStages, StageLock, StagePins, StagePlan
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
) -> StageRecipe:
    recipe = env.root / directory / "conanfile.py"
    recipe.parent.mkdir(parents=True)
    (recipe.parent / "stage.txt").write_text(directory)
    # This flow uses an explicit lookup instead of a package naming convention.
    roles = {
        "demo.cpu.be.netlist": ("demo.cpu", "synth"),
        "alternate-build": ("demo.cpu", "synth"),
        "demo.cpu.be.result": ("demo.cpu", "route"),
        "demo.cpu.dft.insert": ("demo.cpu", "dft"),
        "demo.cpu.dft.scan": ("demo.cpu", "scan"),
        "demo.cpu.verification.instrument": ("demo.cpu", "instrument"),
        "demo.cpu.formal.proof": ("demo.cpu", "prove"),
        "demo.cpu.impl.output": ("demo.cpu", "impl"),
        "demo.soc.be.netlist": ("demo.soc", "synth"),
        "demo.library.lib.generate": ("demo.library", "generate"),
        "demo.library.qa.result": ("demo.library", "qualify"),
        "demo.board.test.report": ("demo.board", "report"),
        "demo.left.be.output": ("demo.left", "final"),
        "demo.right.be.output": ("demo.right", "final"),
        "demo.design.impl.netlist": ("demo.design", "synth"),
        "demo.design.impl.layout": ("demo.design", "route"),
    }
    owner, stage = roles[ref.package_name]
    packages = {key: parent.package_name for key, parent in upstream.items()}
    packages[stage] = ref.package_name
    versions = {key: str(parent).partition("/")[2] for key, parent in upstream.items()}
    primary = next(
        (key for key, parent in upstream.items() if parent.package_name == owner), "primary"
    )
    dependencies = tuple(map(str, requires))
    recipe.write_text(
        "from vectra.api.recipes import StageRecipe\n\n"
        "class Stage(StageRecipe):\n"
        f"    component = {owner!r}\n"
        "    schema_version = '1.0'\n"
        f"    stage = {stage!r}\n"
        f"    primary_stage = {primary!r}\n"
        f"    version = {ref.version!r}\n"
        f"    upstream = {versions!r}\n"
        f"    requires_packages = {dependencies!r}\n"
        "    artifacts = {'stage.txt': 'stage.txt'}\n"
        "    @staticmethod\n"
        "    def package_name(component, stage):\n"
        f"        return {packages!r}[stage]\n"
    )
    result = locked_recipe(env.catalog, recipe)
    assert isinstance(result, StageRecipe)
    return result


def test_primary_serves_its_own_result_with_only_its_archive_downloaded(env: Sandbox) -> None:
    tech = env.package(Ref("demo.techlib/1.0"), files={"tech.lef": "technology"})
    tech.component_kind = ComponentKind.TECHLIB
    library = env.publish(tech)
    memory = env.package(Ref("demo.sram-256x32/1.0"), files={"memory.gds": "layout"})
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
        PackageInput(Ref("demo.techlib/1.0"), component_kind=ComponentKind.TECHLIB)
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
    assert result.lineage
    assert set(result.lineage.stages) == {"synth", "scan"}
    incompatible = _stage_recipe(
        env, "alternate", Ref("demo.cpu.be.netlist/1.1"), upstream={"rtl": main.ref}
    ).publish(env.catalog)
    with pytest.raises(Conflict, match="synth"):
        result.lineage.merge(
            StagePins(
                primary=str(main.ref),
                package_id=result.lineage.package_id,
                stages={"synth": str(incompatible.binary_ref)},
            )
        )
    assert result.component_kind is ComponentKind.HARD_MACRO
    assert consumer.info(main.ref).primary_ref == main.ref
    with pytest.raises(NotFound):
        consumer.get_result(library.ref, Ref("demo.techlib.be.result/1.0"))


@pytest.mark.parametrize("editable", [False, True])
def test_route_rejects_scan_from_another_synthesis(
    env: Sandbox, monkeypatch: pytest.MonkeyPatch, *, editable: bool
) -> None:
    primary = env.publish(PackageInput(_CPU, primary=True))
    original = _stage_recipe(env, "synth", _NETLIST, upstream={"rtl": primary.ref})
    original.publish(env.catalog)
    scan_ref = Ref("demo.cpu.dft.scan/1.0")
    scan = _stage_recipe(env, "scan", scan_ref, upstream={"synth": _NETLIST})
    scan.publish(env.catalog)
    # Different physical names intentionally avoid Conan's same-name version check.
    alternate = Ref("alternate-build/2.0")
    other = _stage_recipe(env, "other", alternate, upstream={"rtl": primary.ref})
    other.publish(env.catalog)
    route = _stage_recipe(
        env, "route", Ref("demo.cpu.be.result/3.2"), upstream={"scan": scan_ref, "synth": alternate}
    )
    if editable:
        workspace = Workspace(env.catalog, env.root / "project/conanws.yml")
        for stage in (original, other, scan):
            workspace.add(stage.lockfile.parent)
        monkeypatch.chdir(workspace.path.parent)
    with trace_operations() as trace, pytest.raises(Conflict, match="Conflicting synth") as failure:
        route.dependency_packages(env.catalog)
    assert trace.package_downloads == 0
    assert str(alternate) in str(failure.value) and str(_NETLIST) in str(failure.value)
    if not editable:
        with pytest.raises(Conflict, match="Conflicting synth"):
            route.publish(env.catalog)


@pytest.mark.parametrize("editable", [False, True])
def test_cross_component_stage_requires_primary(
    env: Sandbox, monkeypatch: pytest.MonkeyPatch, *, editable: bool
) -> None:
    primary = env.publish(PackageInput(_CPU, primary=True))
    synth = _stage_recipe(env, "synth", Ref("alternate-build/2.0"), upstream={"rtl": primary.ref})
    synth.publish(env.catalog)
    path = write_rtl_recipe(
        env.root / "consumer",
        Ref("consumer/1.0"),
        '    requires_packages = ("alternate-build/2.0",)\n',
    )
    consumer = locked_recipe(env.catalog, path)
    if editable:
        workspace = Workspace(env.catalog, env.root / "project/conanws.yml")
        workspace.add(synth.lockfile.parent)
        monkeypatch.chdir(workspace.path.parent)
    with (
        trace_operations() as trace,
        pytest.raises(InvalidPackage, match=r"Use the primary demo\.cpu"),
    ):
        consumer.dependency_packages(env.catalog)
    assert trace.package_downloads == 0


def test_route_rejects_different_versions_of_the_same_synth(env: Sandbox) -> None:
    primary = env.publish(PackageInput(_CPU, primary=True))
    for version in ("1.0", "2.0"):
        ref = Ref.from_fields(_NETLIST.package_name, version)
        _stage_recipe(env, version, ref, upstream={"rtl": primary.ref}).publish(env.catalog)
    scan = _stage_recipe(
        env, "scan", Ref("demo.cpu.dft.scan/1.0"), upstream={"synth": _NETLIST}
    ).publish(env.catalog)
    # Conan may already reject this while creating the lock.
    with pytest.raises(CatalogError, match=r"demo\.cpu\.be\.netlist"):
        route = _stage_recipe(
            env, "route", Ref("demo.cpu.be.result/3.2"), upstream={"synth": ref, "scan": scan.ref}
        )
        route.dependency_packages(env.catalog)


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
    duplicate.component = main.ref.package_name
    duplicate.stage = "synth"
    duplicate.schema_version = "1.0"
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
    assert first.lineage
    request = ComponentStages(
        main.ref, first.lineage.package_id, {"synth": _NETLIST.package_name}, {"synth": "latest"}
    )
    with pytest.raises(InvalidPackage, match="Multiple published recipe revisions"):
        reader.resolve_stages(request)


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
    technology = Ref("demo.techlib/1.0")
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
    coordinates = Ref("demo.sram/1.0")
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
    result.component = primary.ref.package_name
    result.stage = "synth"
    result.schema_version = "1.0"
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
        component=primary.ref.package_name,
        stage="route",
        schema_version="1.0",
    )
    env.publish(local_result, dependencies=(primary.ref,))
    with trace_operations() as trace:
        result = env.new_catalog().get_result(primary.ref, result_ref)
    assert result.files == {"gds": layout}
    assert result.binary_ref is not None
    assert env.catalog.get(result.binary_ref).files == result.files
    assert trace.package_downloads == 0


def test_direct_lookup_rejects_multiple_binaries_for_one_recipe(env: Sandbox) -> None:
    primary = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    result = env.package(_NETLIST, files={"netlist": "first"})
    result.primary_ref = primary.ref
    result.component = primary.ref.package_name
    result.stage = "synth"
    result.schema_version = "1.0"
    result.component_kind = primary.component_kind
    first = env.publish(result, dependencies=(primary.ref,))
    result.files["netlist"].write_text("another binary")
    second = publish(env.catalog, FIXTURE_RECIPE, result, dependencies=(primary.ref,), seed=True)
    assert first.ref == second.ref
    assert first.binary_ref != second.binary_ref
    with pytest.raises(Conflict, match="Multiple published binaries"):
        env.new_catalog().get_result(primary.ref, _NETLIST)


def test_flow_specific_stages_and_immutable_history(env: Sandbox) -> None:
    rtl = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    prep = Ref("demo.cpu.verification.instrument/2.0")
    first = _stage_recipe(env, "prep", prep, upstream={"rtl": rtl.ref}).publish(env.catalog)
    assert first.lineage is not None
    request = ComponentStages(
        rtl.ref,
        first.lineage.package_id,
        {"instrument": prep.package_name, "prove": "demo.cpu.formal.proof"},
        {"prove": "latest"},
    )
    for version in ("1.9", "1.10"):
        proof = Ref(f"demo.cpu.formal.proof/{version}")
        _stage_recipe(env, version, proof, upstream={"instrument": first.ref}).publish(env.catalog)
    reader = env.new_catalog()
    with trace_operations() as search:
        pins = reader.resolve_stages(request)
    assert pins.stages["prove"].startswith("demo.cpu.formal.proof/1.10#")
    assert search.package_downloads == 0 and search.recipe_downloads == 1
    assert pins.result(reader, "instrument").ref == first.ref
    _check_pins(env, request, pins)
    newer = _stage_recipe(
        env, "prep2", Ref("demo.cpu.verification.instrument/2.1"), upstream={"rtl": rtl.ref}
    ).publish(env.catalog)
    assert reader.resolve_stages(request) == pins
    assert request.result(reader, "instrument").ref == first.ref
    only = replace(request, results={"instrument": newer.ref.version})
    assert only.result(reader).ref == newer.ref
    for version in ("latest", "1.10"):
        both = replace(request, results={"instrument": "2.1", "prove": version})
        with pytest.raises(Conflict, match="instrument"):
            reader.resolve_stages(both)


def test_multiple_results_share_exact_predecessors(env: Sandbox) -> None:
    root = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    first = _stage_recipe(env, "first", _NETLIST, upstream={"rtl": root.ref}).publish(env.catalog)
    assert first.lineage
    for name in ("route", "scan"):
        destination = "demo.cpu.be.result" if name == "route" else "demo.cpu.dft.scan"
        _stage_recipe(env, name, Ref(f"{destination}/1.0"), upstream={"synth": first.ref}).publish(
            env.catalog
        )
    request = ComponentStages(
        root.ref,
        first.lineage.package_id,
        {"route": "demo.cpu.be.result", "scan": "demo.cpu.dft.scan"},
        {"route": "latest", "scan": "latest"},
    )
    plan = StagePlan({"demo.cpu": request}, env.root / "components.lock")
    reader = env.new_catalog()
    with trace_operations() as trace:
        initial = plan.freeze(reader)
    assert trace.recipe_downloads == 2 and trace.package_downloads == 0
    assert initial.components["demo.cpu"].stages["synth"] == first.binary_ref
    initial.save(env.root / "components.lock")
    second = _stage_recipe(
        env, "second", Ref("demo.cpu.be.netlist/2.0"), upstream={"rtl": root.ref}
    ).publish(env.catalog)
    _stage_recipe(
        env, "scan2", Ref("demo.cpu.dft.scan/2.0"), upstream={"synth": second.ref}
    ).publish(env.catalog)
    with pytest.raises(Conflict, match="Incompatible selections for synth"):
        plan.freeze(reader, refresh=True)
    assert plan.freeze(reader, update=True) == initial


def test_published_layout_survives_flow_changes(env: Sandbox) -> None:
    root = _generic_recipe(env, "design").publish(env.catalog)
    synth = _stage_recipe(
        env, "synth", Ref("demo.design.impl.netlist/1.0"), upstream={"rtl": root.ref}
    ).publish(env.catalog)
    layout = _stage_recipe(
        env, "layout", Ref("demo.design.impl.layout/2.0"), upstream={"synth": synth.ref}
    ).publish(env.catalog)
    assert layout.lineage and layout.schema_version == "1.0"
    request = ComponentStages(
        root.ref,
        layout.lineage.package_id,
        {"synth": synth.ref.package_name, "route": layout.ref.package_name},
        {"route": "latest"},
    )
    plan = StagePlan({"demo.design": request}, env.root / "components.lock")
    locked = plan.freeze(env.catalog)
    locked.save(env.root / "components.lock")
    inserted = replace(
        request,
        packages={**request.packages, "opt": "demo.design.opt"},
    )
    removed = replace(request, packages={"route": layout.ref.package_name})
    for changed in (inserted, removed):
        current = replace(plan, components={"demo.design": changed})
        with trace_operations() as trace:
            assert current.freeze(env.catalog) == locked
            assert current.freeze(env.catalog, update=True) == locked
            assert current.freeze(env.catalog, refresh=True) == locked
            assert (
                current.resolve(env.catalog)["demo.design"]
                == locked.components["demo.design"].pins()
            )
        assert trace.package_downloads == 0
        assert changed.result(env.catalog).ref == layout.ref


def _check_pins(env: Sandbox, request: ComponentStages, pins: StagePins) -> None:
    reader = env.new_catalog()
    plan = StagePlan({"demo.cpu": request}, env.root / "components.lock")
    plan.freeze(env.catalog).save(env.root / "components.lock")
    with trace_operations() as trace:
        result = plan.resolve(reader)
    assert trace.package_downloads == 0 and trace.source_clones == 0
    assert trace.recipe_downloads == 1
    assert result["demo.cpu"] == pins
    broken = {**pins.stages, "instrument": pins.stages["instrument"].rsplit("#", 1)[0] + "#bad"}
    with pytest.raises(NotFound, match="Missing published binary"):
        reader.resolve_stages(request, lock=pins.model_copy(update={"stages": broken}))
    assert pins.result(reader, "prove").files["stage.txt"].read_text() == "1.10"
    with pytest.raises(Conflict, match="primary configurations"):
        reader.resolve_stages(replace(request, package_id="abcdef"), lock=pins)
    with pytest.raises(NotFound, match="No compatible"):
        reader.resolve_stages(replace(request, package_id="abcdef"))
    with pytest.raises(Conflict, match="Incomplete"):
        reader.resolve_stages(
            request, lock=pins.model_copy(update={"stages": {"prove": pins.stages["prove"]}})
        )
    with pytest.raises(Conflict, match="Component set differs"):
        replace(plan, components={}).freeze(reader)
    with pytest.raises(InvalidPackage, match="Unknown stages"):
        replace(request, results={"oops": "latest"})
    with pytest.raises(InvalidPackage, match="at least one result"):
        replace(request, results={})
    with pytest.raises(InvalidPackage, match="Expected a stage version"):
        replace(request, results={"prove": "1.0#abc"})
    with pytest.raises(InvalidPackage, match="Missing stage"):
        pins.result(reader, "oops")
    old = reader.resolve_stages(replace(request, results={"prove": "1.9"}))
    assert old.stages["prove"].startswith("demo.cpu.formal.proof/1.9#")


@pytest.mark.parametrize(
    "text",
    [
        "{}",
        "version: 9",
        "version: 1\ncomponents: {}",
        "version: 2\ncomponents: {}\ncomponents: {}",
    ],
)
def test_corrupt_lock_is_not_ignored(tmp_path: Path, text: str) -> None:
    path = tmp_path / "components.lock"
    path.write_text(text)
    with pytest.raises(InvalidPackage, match="Invalid stage lock"):
        StageLock.load(path)


def test_unreadable_component_lock_is_not_treated_as_missing(tmp_path: Path) -> None:
    path = tmp_path / "components.lock"
    path.mkdir()
    with pytest.raises(InvalidPackage, match=r"Cannot read stage lock .*components\.lock"):
        StagePlan({}, path).locked()


def test_matching_versions_require_explicit_selection(env: Sandbox) -> None:
    rtl = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    releases = []
    for version in ("1.0", "1.0.0"):
        ref = Ref(f"demo.cpu.be.netlist/{version}")
        stage = _stage_recipe(env, version, ref, upstream={"rtl": rtl.ref}).publish(env.catalog)
        releases.append(stage.ref.without_revision())
    assert stage.lineage
    request = ComponentStages(
        rtl.ref, stage.lineage.package_id, {"synth": ref.package_name}, {"synth": "latest"}
    )
    # conan_server deduplicates equivalent versions during wildcard search.
    # Supply both published references as a registry with distinct spellings would.
    with (
        patch("vectra._internal.packages.selection.StageResolver.versions", return_value=releases),
        pytest.raises(Conflict, match="Specify an exact version"),
    ):
        env.catalog.resolve_stages(request)
    pins = env.catalog.resolve_stages(replace(request, results={"synth": "1.0.0"}))
    assert pins.stages["synth"].startswith(f"{ref}#")


def test_option_specific_histories(env: Sandbox) -> None:
    root = env.root / "configurable"
    root.mkdir(parents=True)
    path = root / "conanfile.py"
    path.write_text("""from vectra.api.recipes import ComponentRecipe, StageRecipe
from vectra.api.records import ComponentKind

class CPU(ComponentRecipe):
    component_kind=ComponentKind.HARD_MACRO
    name="demo.cpu"
    version="1.0"
    options={"width":["32","64"]}
    default_options={"width":"32"}
""")
    recipe = locked_recipe(env.catalog, path)
    profile = env.catalog._client.home / "profiles/default"
    default = profile.read_text()
    components = []
    for width in ("32", "64"):
        profile.write_text(default + f"\n[options]\ndemo.cpu/*:width={width}\n")
        rtl = recipe.publish(env.catalog)
        result = Ref(f"demo.cpu.impl.output/1.{width}")
        record = _stage_recipe(env, width, result, upstream={"rtl": rtl.ref}).publish(env.catalog)
        assert record.lineage
        components.append(
            ComponentStages(
                rtl.ref,
                record.lineage.package_id,
                {"impl": result.package_name},
                {"impl": "latest"},
            )
        )
    assert components[0].primary == components[1].primary
    assert components[0].package_id != components[1].package_id
    for request, width in zip(components, ("32", "64"), strict=True):
        selection = env.new_catalog().resolve_stages(request)
        assert selection.stages["impl"].startswith(f"demo.cpu.impl.output/1.{width}#")


def test_publish_rejects_mismatched_child_configuration(env: Sandbox) -> None:
    cpu = env.publish(PackageInput(_CPU, component_kind=ComponentKind.HARD_MACRO))
    soc = env.publish(
        PackageInput(Ref("demo.soc/1.0"), component_kind=ComponentKind.HARD_MACRO),
        dependencies=(cpu.ref,),
    )
    synth = _stage_recipe(
        env, "soc-synth", Ref("demo.soc.be.netlist/1.0"), upstream={"rtl": soc.ref}
    )
    wrong = StagePins(primary=str(cpu.ref), package_id="abcdef", stages={})
    with pytest.raises(InvalidPackage, match=r"demo\.cpu disagrees with the Conan graph"):
        synth.publish(env.catalog, selected_stages={"demo.cpu": wrong})


def _generic_recipe(env: Sandbox, name: str, body: str = "") -> ComponentRecipe:
    path = env.root / name / "conanfile.py"
    path.parent.mkdir(parents=True)
    path.write_text(
        "from vectra.api.recipes import ComponentRecipe\n"
        "class Primary(ComponentRecipe):\n"
        f"    name = 'demo.{name}'\n"
        "    version = '1.0'\n" + body
    )
    primary = locked_recipe(env.catalog, path)
    assert isinstance(primary, ComponentRecipe)
    return primary


def test_partial_primary_lock_survives_publication(env: Sandbox) -> None:
    root = _generic_recipe(env, "library").publish(env.catalog)
    assert root.primary_ref == root.ref and root.component_kind is None
    owner = _generic_recipe(
        env,
        "board",
        "    requires_packages = ('demo.library/1.0',)\n"
        "    component_results = {'demo.library': {'generate': '1.0', 'qualify': 'latest'}}\n",
    )
    with trace_operations() as trace:
        inputs = owner.stage_inputs(env.catalog)
    assert trace.package_downloads == 0
    component = ComponentStages(
        root.ref,
        inputs[root.ref],
        {
            "generate": "demo.library.lib.generate",
            "qualify": "demo.library.qa.result",
            "optional": "demo.library.qa.sim",
        },
        owner.requested_results()["demo.library"],
    )
    plan = StagePlan({"demo.library": component}, owner.stage_lockfile)
    first = plan.freeze(env.catalog)
    assert first.components["demo.library"].stages == {"generate": None, "qualify": None}
    first.save(owner.stage_lockfile)
    _check_pending(env, plan, owner, component)
    generated = _stage_recipe(
        env, "generate", Ref("demo.library.lib.generate/1.0"), upstream={"source": root.ref}
    ).publish(env.catalog)
    assert plan.freeze(env.catalog) == first
    partial = plan.freeze(env.catalog, update=True)
    partial.save(owner.stage_lockfile)
    locked = partial.components["demo.library"]
    assert locked.stages == {"generate": generated.binary_ref, "qualify": None}
    assert component.result(env.catalog, "generate", lock=locked).ref == generated.ref
    _check_inherited_subset(env, plan, locked.pins())
    _check_completion(env, owner, plan, generated.ref)


def _check_inherited_subset(env: Sandbox, plan: StagePlan, pins: StagePins) -> None:
    downstream = StagePlan(plan.components, inherited={"demo.library": pins})
    assert downstream.resolve_component(env.catalog, "demo.library") == pins
    with pytest.raises(NotFound, match="No compatible qualify"):
        downstream.resolve(env.catalog)


def _check_pending(
    env: Sandbox, plan: StagePlan, owner: ComponentRecipe, component: ComponentStages
) -> None:
    published = owner.publish(env.catalog)
    reader = env.new_catalog()
    with trace_operations() as trace:
        record = reader.info(published.ref)
    assert trace.package_downloads == 0 and trace.source_clones == 0
    assert record.component_results == owner.requested_results()
    assert record.stage_lock == StageLock.load(owner.stage_lockfile)
    downstream = StagePlan({"demo.library": component}, snapshot=record.stage_lock)
    with pytest.raises(InvalidPackage, match="cannot override"):
        replace(downstream, path=env.root / "components.lock")
    with pytest.raises(InvalidPackage, match="stage-lock --update"):
        downstream.resolve(reader)
    with pytest.raises(InvalidPackage, match="Only a primary"):
        downstream.freeze(reader)
    with pytest.raises(InvalidPackage, match="Lock unchanged"):
        plan.freeze(reader, refresh=True, component="demo.library")
    with pytest.raises(InvalidPackage, match="either"):
        plan.freeze(reader, update=True, refresh=True)
    with pytest.raises(InvalidPackage, match="requires --refresh"):
        plan.freeze(reader, component="demo.library")
    with pytest.raises(InvalidPackage, match="Unknown component"):
        plan.freeze(reader, refresh=True, component="demo.other")


def _check_completion(env: Sandbox, owner: ComponentRecipe, plan: StagePlan, ref: Ref) -> None:
    old = owner.publish(env.catalog)
    final = _stage_recipe(
        env, "qualify", Ref("demo.library.qa.result/3.0"), upstream={"generate": ref}
    ).publish(env.catalog)
    with pytest.raises(InvalidPackage, match="stage-lock --update"):
        plan.resolve(env.catalog)
    updated = plan.freeze(env.catalog, update=True)
    assert updated.components["demo.library"].stages["qualify"] == final.binary_ref
    updated.save(owner.stage_lockfile)
    new = owner.publish(env.catalog)
    assert old.ref != new.ref
    reader = env.new_catalog()
    current = reader.info(new.ref)
    assert current.stage_lock == updated
    original = reader.info(old.ref)
    assert (
        original.stage_lock
        and original.stage_lock.components["demo.library"].stages["qualify"] is None
    )
    pins = StagePlan(plan.components, snapshot=current.stage_lock).resolve(reader)
    assert pins["demo.library"].result(reader, "qualify").ref == final.ref
    stage = _stage_recipe(
        env, "board-stage", Ref("demo.board.test.report/2.0"), upstream={"board": new.ref}
    )
    assert stage.publish(env.catalog, selected_stages=pins).selected_stages == pins
    with pytest.raises(CatalogError, match="Only a ComponentRecipe"):
        stage_file = stage.lockfile.with_name("conanfile.py")
        stage_file.write_text(
            stage_file.read_text()
            + "\n    component_results = {'demo.library': {'generate': '1.1'}}\n"
        )
        env.catalog.read_recipe(stage_file)


def test_targeted_refresh_preserves_other_components_and_fixed_inputs(env: Sandbox) -> None:
    left = _generic_recipe(env, "left").publish(env.catalog)
    right = _generic_recipe(env, "right").publish(env.catalog)
    owner = _generic_recipe(
        env, "owner", "    requires_packages = ('demo.left/1.0', 'demo.right/1.0')\n"
    )
    components = {
        ref.package_name: ComponentStages(
            ref, package_id, {"final": f"{ref.package_name}.be.output"}, {"final": "latest"}
        )
        for ref, package_id in owner.stage_inputs(env.catalog).items()
    }
    plan = StagePlan(components, owner.stage_lockfile)
    for version in ("1.0", "2.0"):
        for package in (left, right):
            _stage_recipe(
                env,
                package.ref.package_name + version,
                Ref(f"{package.ref.package_name}.be.output/{version}"),
                upstream={"source": package.ref},
            ).publish(env.catalog)
        if version == "1.0":
            initial = plan.freeze(env.catalog)
            initial.save(owner.stage_lockfile)
    assert plan.freeze(env.catalog, update=True) == initial
    refreshed = plan.freeze(env.catalog, refresh=True, component="demo.left")
    assert refreshed.components["demo.right"] == initial.components["demo.right"]
    assert (
        refreshed.components["demo.left"]
        .pins()
        .stages["final"]
        .startswith("demo.left.be.output/2.0#")
    )
    mismatch = replace(components["demo.left"], package_id="ffffffff")
    with pytest.raises(Conflict, match="primary configurations"):
        replace(plan, components={**components, "demo.left": mismatch}).freeze(
            env.catalog, refresh=True, component="demo.left"
        )
    assert StageLock.load(owner.stage_lockfile) == initial


def test_pending_result_does_not_predict_upstream(env: Sandbox) -> None:
    root = _generic_recipe(env, "design").publish(env.catalog)
    first = _stage_recipe(
        env, "first", Ref("demo.design.impl.netlist/1.0"), upstream={"rtl": root.ref}
    ).publish(env.catalog)
    assert first.lineage
    component = ComponentStages(
        root.ref,
        first.lineage.package_id,
        {"synth": first.ref.package_name, "route": "demo.design.impl.layout"},
        {"route": "latest"},
    )
    path = env.root / "components.lock"
    plan = StagePlan({"demo.design": component}, path)
    initial = plan.freeze(env.catalog)
    initial.save(path)
    second = _stage_recipe(
        env, "second", Ref("demo.design.impl.netlist/2.0"), upstream={"rtl": root.ref}
    ).publish(env.catalog)
    _stage_recipe(
        env, "layout", Ref("demo.design.impl.layout/2.0"), upstream={"synth": second.ref}
    ).publish(env.catalog)
    pending = initial.components["demo.design"]
    assert pending.stages == {"route": None}
    stale = pending.model_copy(update={"stages": {"route": None, "synth": first.binary_ref}})
    with pytest.raises(Conflict, match="inconsistent locked history"):
        component.result(env.catalog, "synth", lock=stale)
    refreshed = plan.freeze(env.catalog, update=True)
    assert plan.freeze(env.catalog, refresh=True, component="demo.design") == refreshed
    assert refreshed.components["demo.design"].stages["synth"] == second.binary_ref
    assert refreshed.components["demo.design"].stages["route"]
    assert StageLock.load(path) == initial


def test_extending_stage_history_keeps_primary_and_binary_pins() -> None:
    initial = StagePins(primary="cpu/1.0#aaa", package_id="abcdef", stages={})
    binary = "cpu-synth/2.0#bbb:1234#ccc"
    selected = initial.with_stage("synth", binary)
    assert not initial.stages
    assert selected.stages == {"synth": binary}
    with pytest.raises(Conflict, match="synth"):
        selected.with_stage("synth", "cpu-synth/2.0#bbb:1234#ddd")
    with pytest.raises(ValueError, match="Invalid stage"):
        selected.with_stage("rtl", "cpu/1.0#aaa:1234#ccc")
