"""Resolve a component's published results from its exact primary revision."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_git import git_commit, git_repository, git_upstream
from tests.fixture_publication import export_recipe, publish, registry_refs
from tests.fixture_stages import RegistryStage
from tests.graph_helpers import Graph
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.native_recipes import LocalRecipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.publication import PackageInput
from vectra._internal.stages import ComponentStages, StageLock, StagePins
from vectra._internal.stages.lock import merge_selections
from vectra._internal.stages.resolver import StageResolver
from vectra._internal.stages.selection import StagePlan
from vectra.api.errors import CatalogError, Conflict, InvalidPackage, NotFound
from vectra.api.recipes import StageRecipe
from vectra.api.records import Record, Ref
from vectra.api.runtime import Package, Stage, StageContext
from vectra.api.runtime.context import RecipeContext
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
) -> RegistryStage:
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
        "from tests.fixture_stages import registry_stage\n\n"
        f"class Stage(registry_stage({stage!r}, {primary!r}, {packages!r}, {versions!r})):\n"
        f"    component = {owner!r}\n"
        f"    version = {ref.version!r}\n"
        f"    requires_packages = {dependencies!r}\n"
        "    artifacts = {'stage.txt': 'stage.txt'}\n"
    )
    result = locked_recipe(env.catalog, recipe)
    assert isinstance(result, RegistryStage)
    return result


def test_primary_serves_its_own_result_with_only_its_archive_downloaded(env: Sandbox) -> None:
    tech = env.package(Ref("demo.techlib/1.0"), files={"tech.lef": "technology"})
    tech.primary = True
    library = env.publish(tech)
    memory = env.package(Ref("demo.sram-256x32/1.0"), files={"memory.gds": "layout"})
    memory.primary = True
    published = env.publish(memory, dependencies=(library.ref,))

    consumer = env.new_catalog()
    with trace_operations() as trace:
        result = consumer.get_result(published.ref, published.ref)

    assert result.ref == result.primary_ref == published.ref
    assert "component_kind" not in result.to_dict()
    assert result.files["memory.gds"].read_text() == "layout"
    assert trace.package_downloads == 1
    assert trace.source_clones == 0
    with pytest.raises(NotFound):
        consumer.get_result(published.ref, Ref("demo.sram-256x32.be.netlist/1.0"))


def test_components_can_release_a_new_version_and_add_stages_later(env: Sandbox) -> None:
    first = env.publish(PackageInput(_CPU, primary=True))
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
    second = env.publish(PackageInput(Ref("demo.cpu/2.0"), {"edition": 2}, primary=True))
    new_ref = Ref("demo.cpu.be.netlist/2.0")
    new_result = _stage_recipe(env, "new-synth", new_ref, upstream={"rtl": second.ref})
    assert (
        consumer.get_result(second.ref, new_result.publish(env.catalog).ref).primary_ref
        == second.ref
    )
    assert consumer.get_result(first.ref, _NETLIST).files["stage.txt"].read_text() == "old-synth"


def test_rtl_revisions_keep_dft_and_backend_bound_to_their_original_rtl(env: Sandbox) -> None:  # noqa: PLR0914 - Compare two source revisions and their stage results.
    root = env.root / "rtl"
    path = write_rtl_recipe(root, _CPU, "    component_kind = 'hard-macro'\n")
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
    first = env.catalog.context(rtl, expected=StageContext).publish()
    dft = Ref("demo.cpu.dft.insert/1.0")
    insertion = _stage_recipe(env, "insertion", dft, upstream={"rtl": _CPU})
    old_dft = insertion.publish(env.catalog)
    old_be = _stage_recipe(env, "synth", _NETLIST, upstream={"dft": dft}).publish(env.catalog)

    git_commit(root, {"cpu.sv": updated}, push=True)
    second = env.catalog.context(rtl, expected=StageContext).publish()
    consumer = env.new_catalog()
    assert first.ref != second.ref
    assert set(registry_refs(consumer, f"{_CPU}#*")) == {first.ref, second.ref}
    for reference, contents in ((first.ref, original), (_CPU, updated)):
        fetched = consumer.get(reference, with_sources=True)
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
    library = env.publish(PackageInput(Ref("demo.techlib/1.0"), primary=True))
    main = env.publish(PackageInput(_CPU, primary=True), dependencies=(library.ref,))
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
    assert result._metadata.lineage
    assert set(result._metadata.lineage.stages) == {"synth", "scan"}
    incompatible = _stage_recipe(
        env, "alternate", Ref("demo.cpu.be.netlist/1.1"), upstream={"rtl": main.ref}
    ).publish(env.catalog)
    with pytest.raises(Conflict, match="synth"):
        result._metadata.lineage.merge(
            StagePins(
                primary=str(main.ref),
                package_id=result._metadata.lineage.package_id,
                stages={"synth": str(incompatible.binary_ref)},
            )
        )
    assert "component_kind" not in result.to_dict()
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
    main = env.publish(PackageInput(_CPU, primary=True))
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
    primary = env.publish(PackageInput(_CPU, primary=True))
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
    main = env.publish(PackageInput(_CPU, primary=True))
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
    main = env.publish(PackageInput(_CPU, primary=True))
    recipe = _stage_recipe(env, "synth", _NETLIST, upstream={"rtl": main.ref})
    first = recipe.publish(env.catalog)
    duplicate = env.package(_NETLIST, files={"stage.txt": "duplicate"})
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
    assert first._metadata.lineage
    request = ComponentStages(
        main.ref,
        first._metadata.lineage.package_id,
        {"synth": _NETLIST.package_name},
        {"synth": "latest"},
    )
    with pytest.raises(InvalidPackage, match="Multiple published recipe revisions"):
        StageResolver(reader, request).resolve()


@pytest.mark.parametrize("mix_inputs", [False, True])
def test_publication_rejects_an_upstream_from_another_component(
    env: Sandbox, *, mix_inputs: bool
) -> None:
    cpu = env.publish(PackageInput(_CPU, primary=True))
    dma = env.publish(PackageInput(Ref("demo.dma/1.0"), primary=True))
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
    primary = env.publish(PackageInput(_CPU, primary=True))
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
        if downstream:
            recipe.publish(env.catalog)
        else:
            env.catalog.context(recipe, expected=StageContext).publish()


def test_publication_rejects_an_editable_transitive_input(
    env: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    technology = Ref("demo.techlib/1.0")
    library = env.publish(PackageInput(technology, primary=True))
    primary = env.publish(PackageInput(_CPU, primary=True), dependencies=(library.ref,))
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
    release.primary = True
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
    primary = env.publish(PackageInput(_CPU, primary=True))
    path = env.root / "recipe-only"
    result = env.package(_NETLIST, files={"stage.txt": "netlist"})
    result.primary_ref = primary.ref
    result.component = primary.ref.package_name
    result.stage = "synth"
    result.schema_version = "1.0"
    LocalRecipe(result, (str(primary.ref),)).write(path)
    env.catalog._client.upload(export_recipe(env.catalog, path))
    with pytest.raises(NotFound, match="No published binary"):
        env.new_catalog().get_result(primary.ref, _NETLIST)


def test_external_result_verifies_binary_identity_without_fetching_archive(env: Sandbox) -> None:
    primary = env.publish(PackageInput(_CPU, primary=True))
    result_ref = Ref("demo.cpu.be.result/1.0")
    layout = env.root / "shared" / "cpu.gds"
    local_result = PackageInput(
        result_ref,
        files={"gds": layout},
        external_names=frozenset({"gds"}),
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
    optional = env.catalog.get(result.binary_ref, with_sources=True)
    assert optional.source is None and optional.binary_ref == result.binary_ref
    assert trace.package_downloads == 0


def test_direct_lookup_rejects_multiple_binaries_for_one_recipe(env: Sandbox) -> None:
    primary = env.publish(PackageInput(_CPU, primary=True))
    result = env.package(_NETLIST, files={"netlist": "first"})
    result.primary_ref = primary.ref
    result.component = primary.ref.package_name
    result.stage = "synth"
    result.schema_version = "1.0"
    first = env.publish(result, dependencies=(primary.ref,))
    result.files["netlist"].write_text("another binary")
    second = publish(env.catalog, FIXTURE_RECIPE, result, dependencies=(primary.ref,), seed=True)
    assert first.ref == second.ref
    assert first.binary_ref != second.binary_ref
    with pytest.raises(Conflict, match="Multiple published binaries"):
        env.new_catalog().get_result(primary.ref, _NETLIST)


def test_flow_specific_stages_and_immutable_history(env: Sandbox) -> None:
    rtl = env.publish(PackageInput(_CPU, primary=True))
    prep = Ref("demo.cpu.verification.instrument/2.0")
    first = _stage_recipe(env, "prep", prep, upstream={"rtl": rtl.ref}).publish(env.catalog)
    assert first._metadata.lineage is not None
    request = ComponentStages(
        rtl.ref,
        first._metadata.lineage.package_id,
        {"instrument": prep.package_name, "prove": "demo.cpu.formal.proof"},
        {"prove": "latest"},
    )
    for version in ("1.9", "1.10"):
        proof = Ref(f"demo.cpu.formal.proof/{version}")
        _stage_recipe(env, version, proof, upstream={"instrument": first.ref}).publish(env.catalog)
    reader = env.new_catalog()
    with trace_operations() as search:
        pins = StageResolver(reader, request).resolve()
    assert pins.stages["prove"].startswith("demo.cpu.formal.proof/1.10#")
    assert search.package_downloads == 0 and search.recipe_downloads == 1
    assert pins.result(reader, "instrument").ref == first.ref
    _check_pins(env, request, pins)
    newer = _stage_recipe(
        env, "prep2", Ref("demo.cpu.verification.instrument/2.1"), upstream={"rtl": rtl.ref}
    ).publish(env.catalog)
    assert StageResolver(reader, request).resolve() == pins
    only = replace(request, results={"instrument": newer.ref.version})
    assert StageResolver(reader, only).resolve().result(reader, "instrument").ref == newer.ref
    for version in ("latest", "1.10"):
        both = replace(request, results={"instrument": "2.1", "prove": version})
        with pytest.raises(Conflict, match="instrument"):
            StageResolver(reader, both).resolve()


def test_multiple_results_share_exact_predecessors(env: Sandbox) -> None:
    root = env.publish(PackageInput(_CPU, primary=True))
    first = _stage_recipe(env, "first", _NETLIST, upstream={"rtl": root.ref}).publish(env.catalog)
    assert first._metadata.lineage
    for name in ("route", "scan"):
        destination = "demo.cpu.be.result" if name == "route" else "demo.cpu.dft.scan"
        _stage_recipe(env, name, Ref(f"{destination}/1.0"), upstream={"synth": first.ref}).publish(
            env.catalog
        )
    request = ComponentStages(
        root.ref,
        first._metadata.lineage.package_id,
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
    with pytest.raises(
        Conflict, match=r"Selecting scan/latest for demo.cpu/1.0.*Incompatible selections for synth"
    ):
        plan.freeze(reader, refresh=True)
    assert plan.freeze(reader, update=True) == initial
    route = StageResolver(reader, replace(request, results={"route": "latest"})).resolve()
    downstream = StagePlan(plan.components, inherited={"demo.cpu": route})
    with pytest.raises(Conflict, match="Incompatible selections for synth"):
        downstream.resolve_component(reader, "demo.cpu")


def test_published_layout_survives_flow_changes(env: Sandbox) -> None:
    root = env.catalog.context(_generic_recipe(env, "design"), expected=StageContext).publish()
    synth = _stage_recipe(
        env, "synth", Ref("demo.design.impl.netlist/1.0"), upstream={"rtl": root.ref}
    ).publish(env.catalog)
    layout = _stage_recipe(
        env, "layout", Ref("demo.design.impl.layout/2.0"), upstream={"synth": synth.ref}
    ).publish(env.catalog)
    assert layout._metadata.lineage and layout.schema_version == "1.0"
    request = ComponentStages(
        root.ref,
        layout._metadata.lineage.package_id,
        {"synth": synth.ref.package_name, "route": layout.ref.package_name},
        {"route": "latest"},
    )
    plan = StagePlan({"demo.design": request}, env.root / "components.lock")
    locked = plan.freeze(env.catalog)
    locked.save(env.root / "components.lock")
    downstream = StagePlan(plan.components, inherited={"demo.design": layout._metadata.lineage})
    assert (
        downstream.resolve_component(env.catalog, "demo.design")
        == locked.components["demo.design"].pins()
    )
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
                current.resolve_component(env.catalog, "demo.design")
                == locked.components["demo.design"].pins()
            )
        assert trace.package_downloads == 0
        assert (
            StageResolver(env.catalog, changed).resolve().result(env.catalog, "route").ref
            == layout.ref
        )


def _check_pins(env: Sandbox, request: ComponentStages, pins: StagePins) -> None:
    reader = env.new_catalog()
    plan = StagePlan({"demo.cpu": request}, env.root / "components.lock")
    plan.freeze(env.catalog).save(env.root / "components.lock")
    with trace_operations() as trace:
        result = plan.resolve_component(reader, "demo.cpu")
    assert trace.package_downloads == 0 and trace.source_clones == 0
    assert trace.recipe_downloads == 1
    assert result == pins
    broken = {**pins.stages, "instrument": pins.stages["instrument"].rsplit("#", 1)[0] + "#bad"}
    with pytest.raises(NotFound, match="Missing published binary"):
        pins.model_copy(update={"stages": broken}).require_binaries(reader)
    with pytest.raises(Conflict, match="inconsistent locked history"):
        StageResolver(reader, request).resolve(lock=pins.model_copy(update={"stages": broken}))
    assert pins.result(reader, "prove").files["stage.txt"].read_text() == "1.10"
    with pytest.raises(Conflict, match="primary configurations"):
        StageResolver(reader, replace(request, package_id="abcdef")).resolve(lock=pins)
    with pytest.raises(InvalidPackage, match="Missing stage prove"):
        StageResolver(reader, replace(request, package_id="abcdef")).resolve().result(
            reader, "prove"
        )
    with pytest.raises(Conflict, match="Incomplete"):
        StageResolver(reader, request).resolve(
            lock=pins.model_copy(update={"stages": {"prove": pins.stages["prove"]}})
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
    old = StageResolver(reader, replace(request, results={"prove": "1.9"})).resolve()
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
    rtl = env.publish(PackageInput(_CPU, primary=True))
    releases = []
    for version in ("1.0", "1.0.0"):
        ref = Ref(f"demo.cpu.be.netlist/{version}")
        stage = _stage_recipe(env, version, ref, upstream={"rtl": rtl.ref}).publish(env.catalog)
        releases.append(stage.ref.without_revision())
    assert stage._metadata.lineage
    request = ComponentStages(
        rtl.ref,
        stage._metadata.lineage.package_id,
        {"synth": ref.package_name},
        {"synth": "latest"},
    )
    # conan_server deduplicates equivalent versions during wildcard search.
    # Supply both published references as a registry with distinct spellings would.
    with (
        patch("vectra._internal.stages.resolver.StageResolver.versions", return_value=releases),
        pytest.raises(Conflict, match="Specify an exact version"),
    ):
        StageResolver(env.catalog, request).resolve()
    pins = StageResolver(env.catalog, replace(request, results={"synth": "1.0.0"})).resolve()
    assert pins.stages["synth"].startswith(f"{ref}#")


def test_option_specific_histories(env: Sandbox) -> None:
    root = env.root / "configurable"
    root.mkdir(parents=True)
    path = root / "conanfile.py"
    path.write_text("""from tests.fixture_stages import IdentityRecipe

class CPU(IdentityRecipe):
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
        rtl = env.catalog.context(recipe, expected=StageContext).publish()
        result = Ref(f"demo.cpu.impl.output/1.{width}")
        record = _stage_recipe(env, width, result, upstream={"rtl": rtl.ref}).publish(env.catalog)
        assert record._metadata.lineage
        components.append(
            ComponentStages(
                rtl.ref,
                record._metadata.lineage.package_id,
                {"impl": result.package_name},
                {"impl": "latest"},
            )
        )
    assert components[0].primary == components[1].primary
    assert components[0].package_id != components[1].package_id
    for request, width in zip(components, ("32", "64"), strict=True):
        selection = StageResolver(env.new_catalog(), request).resolve()
        assert selection.stages["impl"].startswith(f"demo.cpu.impl.output/1.{width}#")


def test_publish_rejects_mismatched_child_configuration(env: Sandbox) -> None:
    cpu = env.publish(PackageInput(_CPU, primary=True))
    soc = env.publish(
        PackageInput(Ref("demo.soc/1.0"), primary=True),
        dependencies=(cpu.ref,),
    )
    synth = _stage_recipe(
        env, "soc-synth", Ref("demo.soc.be.netlist/1.0"), upstream={"rtl": soc.ref}
    )
    wrong = StagePins(primary=str(cpu.ref), package_id="abcdef", stages={})
    with pytest.raises(InvalidPackage, match=r"demo\.cpu disagrees with the Conan graph"):
        synth.publish(env.catalog, selected_stages={"demo.cpu": wrong})


def _generic_recipe(env: Sandbox, name: str, body: str = "") -> StageRecipe:
    path = env.root / name / "conanfile.py"
    path.parent.mkdir(parents=True)
    path.write_text(
        "from tests.fixture_stages import IdentityRecipe\n"
        "from vectra.api.recipes import Component\n"
        "class Primary(IdentityRecipe):\n"
        f"    name = 'demo.{name}'\n"
        "    version = '1.0'\n" + body
    )
    primary = locked_recipe(env.catalog, path)
    assert isinstance(primary, StageRecipe)
    return primary


def test_component_boundary_preserves_shared_paths(env: Sandbox) -> None:
    final = (
        "    from tests.test_stage_runtime import REPORT\n"
        "    component_type = Component(primary=IdentityRecipe.stage, final=REPORT)\n"
    )
    for name, body in (
        ("shared", final),
        ("inner", final),
        ("macro", final + "    requires_packages = ('demo.shared/1.0', 'demo.inner/1.0')\n"),
        ("bridge", "    requires_packages = ('demo.shared/1.0',)\n"),
    ):
        env.catalog.context(_generic_recipe(env, name, body), expected=StageContext).publish()

    root = _generic_recipe(
        env, "board", "    requires_packages = ('demo.macro/1.0', 'demo.bridge/1.0')\n"
    )
    context = env.catalog.context(root)
    graph = context.components
    macro, shared = graph["demo.macro"], graph["demo.shared"]
    assert {node.ref.package_name for node in graph.direct} == {"demo.macro", "demo.bridge"}
    assert {node.ref.package_name for node in macro.dependencies} == {
        "demo.shared",
        "demo.inner",
    }
    order = graph.topological(stop_at=lambda node: node is macro)
    assert graph["demo.inner"] in graph.topological()
    assert graph["demo.inner"] not in order and macro in order
    assert order.count(shared) == 1 and order.index(shared) < order.index(graph["demo.bridge"])
    assert set(context._stage_plan.components) == {"demo.macro", "demo.shared"}


class LibraryResult(Package):
    schema_version = "1.0"


GENERATE = Stage("generate", LibraryResult, StageContext)
QUALIFY = Stage("qualify", LibraryResult, StageContext)


def _library_owner(env: Sandbox) -> StageRecipe:
    root = env.catalog.context(
        _generic_recipe(
            env,
            "library",
            """
    @staticmethod
    def package_name(component, stage):
        return {"generate": "demo.library.lib.generate", "qualify": "demo.library.qa.result"}[stage]
    component_type = Component(primary=IdentityRecipe.stage, package_name=package_name)
""",
        ),
        expected=StageContext,
    ).publish()
    assert root.primary_ref == root.ref and "component_kind" not in root.to_dict()
    return _generic_recipe(
        env,
        "board",
        "    requires_packages = ('demo.library/1.0',)\n"
        """    from tests.test_component_results import GENERATE, QUALIFY
    component_results = {"demo.library": {GENERATE: "1.0", QUALIFY: "latest"}}
""",
    )


@pytest.mark.parametrize("with_snapshot", [False, True])
def test_publication_records_only_consumed_results(env: Sandbox, with_snapshot: bool) -> None:
    owner = _library_owner(env)
    generated = _generate(env, "1.0")
    report = _qualify(env, generated, "3.0")
    if with_snapshot:
        owner.lock_components(env.catalog)
    context = env.catalog.context(owner, expected=StageContext)
    library = context.components["demo.library"]
    assert library.selected_stages == {"identity", "generate", "qualify"}
    assert not context._selected_stages
    assert library.result(GENERATE).ref == generated.ref
    published = context.publish()
    reader = env.new_catalog()
    metadata = reader.info(published.ref)._metadata
    assert metadata.selected_stages["demo.library"].stages == {"generate": generated.binary_ref}
    if with_snapshot:
        assert metadata.stage_lock == StageLock.load(owner.stage_lockfile)
    downstream = reader.context(published.ref)
    assert downstream.components["demo.library"].result(QUALIFY).ref == report.ref
    assert downstream.components["demo.library"].result(GENERATE).ref == generated.ref
    assert downstream._selected_stages["demo.library"].stages == {
        "generate": generated.binary_ref,
        "qualify": report.binary_ref,
    }


def _generate(env: Sandbox, version: str) -> Record:
    primary = env.catalog.info(Ref("demo.library/1.0"))
    return _stage_recipe(
        env,
        f"gen-{version}",
        Ref(f"demo.library.lib.generate/{version}"),
        upstream={"source": primary.ref},
    ).publish(env.catalog)


def _qualify(env: Sandbox, generated: Record, version: str) -> Record:
    return _stage_recipe(
        env,
        f"qa-{version}",
        Ref(f"demo.library.qa.result/{version}"),
        upstream={"generate": generated.ref},
    ).publish(env.catalog)


def test_inherited_result_survives_new_incompatible_branch(env: Sandbox) -> None:
    _library_owner(env)
    first = _generate(env, "1.0")
    _qualify(env, first, "3.0")
    owner = _generic_recipe(
        env,
        "reader",
        """
    from tests.test_component_results import QUALIFY
    requires_packages = ("demo.library/1.0",)
    component_results = {"demo.library": {QUALIFY: "latest"}}
""",
    )
    context = env.catalog.context(owner)
    assert context.components["demo.library"].result(GENERATE).ref == first.ref
    published = context.publish()
    _qualify(env, _generate(env, "2.0"), "4.0")
    library = env.new_catalog().context(published.ref).components["demo.library"]
    assert library.result(GENERATE).ref == first.ref
    with pytest.raises(Conflict, match="Incompatible selections for generate"):
        library.result(QUALIFY)


def test_stage_run_captures_its_inputs_before_diagnostics(env: Sandbox) -> None:
    _library_owner(env)
    _qualify(env, _generate(env, "1.0"), "3.0")
    owner = _generic_recipe(
        env,
        "reader",
        """
    from tests.test_component_results import GENERATE, QUALIFY
    from vectra.api.runtime import Stage, StageContext
    requires_packages = ("demo.library/1.0",)
    component_results = {"demo.library": {GENERATE: "1.0", QUALIFY: "latest"}}

    def transform(ctx, directory):
        from vectra.api.runtime import StageResult
        from tests.test_component_results import GENERATE, QUALIFY
        library = ctx.components["demo.library"]
        if directory.name == "fail":
            library.result(QUALIFY)
            raise RuntimeError("failed attempt")
        library.result(GENERATE)
        return StageResult({}, {"stats": {"counts": [1]}})

    stage = Stage("primary", IdentityRecipe.stage.result, StageContext, run=transform)
    component_type = Component(primary=stage)
""",
    )
    ctx = env.catalog.context(owner)
    with pytest.raises(RuntimeError, match="failed attempt"):
        ctx.run(env.root / "fail")
    first = ctx.run()
    assert first.metadata == {"stats": {"counts": (1,)}}
    with pytest.raises(TypeError):
        first.outputs["unexpected"] = env.root  # type: ignore[index]
    second = ctx.run()
    ctx.components["demo.library"].result(QUALIFY)
    for result in (first, second):
        assert result._selected_stages and set(result._selected_stages["demo.library"].stages) == {
            "generate"
        }
    published = ctx.publish(first)
    assert set(published._metadata.selected_stages["demo.library"].stages) == {"generate"}


def test_wrong_declared_type_is_rejected_before_fetch(env: Sandbox) -> None:
    owner = _library_owner(env)
    generated = _generate(env, "1.0")

    class Other(Package):
        schema_version = "1.0"

    wrong = Stage("generate", Other, StageContext)
    library = env.new_catalog().context(owner).components["demo.library"]
    with trace_operations() as trace, pytest.raises(InvalidPackage, match="expected Other"):
        library.result(wrong)
    assert trace.package_downloads == 0
    assert library.result(GENERATE).ref == generated.ref


def test_locked_tool_only_requires_the_requested_archive(env: Sandbox) -> None:
    owner = _library_owner(env)
    netlist = _generate(env, "1.0")
    report = _qualify(env, netlist, "3.0")
    owner.lock_components(env.catalog)
    client = env.catalog._client
    assert client.remote and netlist.binary_ref
    client.run("remove", netlist.binary_ref, "--remote", client.remote, "--confirm")

    reader = env.new_catalog()
    context = reader.context(owner)
    with trace_operations() as trace:
        assert context.components["demo.library"].result(QUALIFY).ref == report.ref
    assert trace.package_downloads == 1
    with pytest.raises(NotFound):
        context.components["demo.library"].result(GENERATE)
    for operation in (owner.lock_components, lambda client: client.context(owner).publish()):
        with pytest.raises(NotFound, match="Missing published binary"):
            operation(env.catalog)


def test_partial_primary_lock_survives_publication(env: Sandbox) -> None:
    owner = _library_owner(env)
    root = env.catalog.info(Ref("demo.library/1.0"))
    with trace_operations() as trace:
        path = owner.lock_components(env.catalog)
    assert trace.package_downloads == 0
    plan = env.catalog.context(owner)._stage_plan
    component = plan.components["demo.library"]
    first = StageLock.load(path)
    assert first.components["demo.library"].stages == {"generate": None, "qualify": None}
    _check_invalid_snapshot(env, owner, first)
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
    assert locked.pins().result(env.catalog, "generate").ref == generated.ref
    _check_inherited_subset(env, plan, locked.pins())
    _check_completion(env, owner, plan, generated.ref)


def _check_invalid_snapshot(env: Sandbox, owner: StageRecipe, first: StageLock) -> None:
    data = first.model_dump(mode="json")
    data["components"]["demo.library"]["stages"]["typo"] = None
    StageLock.model_validate(data).save(owner.stage_lockfile)
    for operation in (lambda client: client.context(owner).publish(), owner.lock_components):
        with pytest.raises(Conflict, match="Stage set changed"):
            operation(env.catalog)


def _check_inherited_subset(env: Sandbox, plan: StagePlan, pins: StagePins) -> None:
    downstream = StagePlan(plan.components, inherited={"demo.library": pins})
    assert downstream.resolve_component(env.catalog, "demo.library") == pins
    with pytest.raises(InvalidPackage, match="Missing stage qualify"):
        downstream.resolve_component(env.catalog, "demo.library").result(env.catalog, "qualify")


def _check_pending(
    env: Sandbox, plan: StagePlan, owner: StageRecipe, component: ComponentStages
) -> None:
    published = env.catalog.context(owner, expected=StageContext).publish()
    reader = env.new_catalog()
    with trace_operations() as trace:
        record = reader.info(published.ref)
        assert reader.context(published.ref).components["demo.library"].selected_stages == {
            "identity"
        }
    assert trace.package_downloads == 0 and trace.source_clones == 0
    assert record.component_results == {"demo.library": {"generate": "1.0", "qualify": "latest"}}
    assert record._metadata.stage_lock == StageLock.load(owner.stage_lockfile)
    downstream = StagePlan({"demo.library": component}, snapshot=record._metadata.stage_lock)
    with pytest.raises(InvalidPackage, match="cannot override"):
        replace(downstream, path=env.root / "components.lock")
    with pytest.raises(InvalidPackage, match="stage-lock --update"):
        downstream.resolve_component(reader, "demo.library").result(reader, "qualify")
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


def _check_named_results(context: RecipeContext, generated: Ref, qualified: Ref) -> None:
    library = context.components["demo.library"]
    assert library.result(GENERATE).ref == generated
    assert library.result(QUALIFY).ref == qualified
    assert library.result(GENERATE).files["stage.txt"].read_text() == "generate"
    assert library.result(QUALIFY).files["stage.txt"].read_text() == "qualify"


def _check_completion(env: Sandbox, owner: StageRecipe, plan: StagePlan, ref: Ref) -> None:
    old = env.catalog.context(owner, expected=StageContext).publish()
    final = _stage_recipe(
        env, "qualify", Ref("demo.library.qa.result/3.0"), upstream={"generate": ref}
    ).publish(env.catalog)
    with pytest.raises(InvalidPackage, match="stage-lock --update"):
        plan.resolve_component(env.catalog, "demo.library").result(env.catalog, "qualify")
    updated = plan.freeze(env.catalog, update=True)
    assert updated.components["demo.library"].stages["qualify"] == final.binary_ref
    updated.save(owner.stage_lockfile)
    new = env.catalog.context(owner, expected=StageContext).publish()
    _check_named_results(env.catalog.context(owner), ref, final.ref)
    assert old.ref != new.ref
    reader = env.new_catalog()
    assert reader.info(new.ref)._metadata.stage_lock == updated
    original = reader.info(old.ref)
    assert (
        original._metadata.stage_lock
        and original._metadata.stage_lock.components["demo.library"].stages["qualify"] is None
    )
    context = reader.context(new.ref)
    library = context.components["demo.library"]
    assert library.selected_stages == {"identity", "generate", "qualify"}
    assert library.result(QUALIFY).ref == final.ref
    stage = _stage_recipe(
        env, "board-stage", Ref("demo.board.test.report/2.0"), upstream={"board": new.ref}
    )
    assert (
        stage.publish(
            env.catalog, selected_stages=context._selected_stages
        )._metadata.selected_stages
        == context._selected_stages
    )
    with pytest.raises(CatalogError, match="Only a primary stage"):
        stage_file = stage.lockfile.with_name("conanfile.py")
        stage_file.write_text(
            stage_file.read_text()
            + "\n    component_results = {'demo.library': {'generate': '1.1'}}\n"
        )
        env.catalog.read_recipe(stage_file)


def test_targeted_refresh_preserves_other_components_and_fixed_inputs(env: Sandbox) -> None:
    left = env.catalog.context(_generic_recipe(env, "left"), expected=StageContext).publish()
    right = env.catalog.context(_generic_recipe(env, "right"), expected=StageContext).publish()
    owner = _generic_recipe(
        env, "owner", "    requires_packages = ('demo.left/1.0', 'demo.right/1.0')\n"
    )
    graph = owner._resolve(env.catalog)
    components = {
        ref.package_name: ComponentStages(
            ref,
            graph.package_id(ref),
            {"final": f"{ref.package_name}.be.output"},
            {"final": "latest"},
        )
        for ref in (left.ref, right.ref)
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
    root = env.catalog.context(_generic_recipe(env, "design"), expected=StageContext).publish()
    first = _stage_recipe(
        env, "first", Ref("demo.design.impl.netlist/1.0"), upstream={"rtl": root.ref}
    ).publish(env.catalog)
    assert first._metadata.lineage
    component = ComponentStages(
        root.ref,
        first._metadata.lineage.package_id,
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
        StageResolver(env.catalog, component).resolve(stale)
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


def test_primary_rejects_untyped_requests(env: Sandbox) -> None:
    with pytest.raises(CatalogError, match="Expected a Stage object"):
        _generic_recipe(
            env,
            "owner",
            "    component_results = {'demo.child': {'typo': 'latest'}}\n",
        )


def test_selection_merge_keeps_compatible_branches_and_rejects_conflicts() -> None:
    root = StagePins(primary="cpu/1.0#abc", package_id="123", stages={})
    synth = root.with_stage("synth", "cpu-synth/1.0#abc:123#def")
    pnr = synth.with_stage("pnr", "cpu-pnr/1.0#abc:123#def")
    assert merge_selections({"cpu": synth}, {"cpu": pnr}) == {"cpu": pnr}
    assert merge_selections({"cpu": pnr}, {"cpu": synth}) == {"cpu": pnr}
    different = root.with_stage("synth", "cpu-synth/2.0#abc:123#def")
    with pytest.raises(Conflict, match="synth"):
        merge_selections({"cpu": pnr}, {"cpu": different})
    with pytest.raises(TypeError):
        synth.stages["synth"] = "changed"  # type: ignore[index]


def test_tool_snapshot_is_consistent_across_component_lookups(env: Sandbox) -> None:
    requests = {
        name: ComponentStages(
            Ref(f"{name}/1.0#abc"), "123", {"synth": f"{name}-synth"}, {"synth": "latest"}
        )
        for name in ("cpu", "dma")
    }
    path = env.root / "components.lock"
    plan = StagePlan(requests, path)
    plan.freeze(env.catalog).save(path)
    assert not plan.resolve_component(env.catalog, "cpu").stages
    path.write_text("invalid snapshot")
    assert not plan.resolve_component(env.catalog, "dma").stages
    with pytest.raises(InvalidPackage, match="Invalid stage lock"):
        plan.freeze(env.catalog)
    with pytest.raises(InvalidPackage, match="Invalid stage lock"):
        StagePlan(requests, path).resolve_component(env.catalog, "dma")
