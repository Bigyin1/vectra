"""Resolve a component's published results from its exact primary revision."""

from pathlib import Path

import pytest

from tests.helpers import locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from vectra._internal.dependency_graph import Graph
from vectra.api.errors import Conflict, InvalidPackage, NotFound
from vectra.api.query import SearchQuery
from vectra.api.recipes import PackageRecipe
from vectra.api.records import ComponentKind, LocalRecord, Ref
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer, Sandbox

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
        result = consumer.get_result(published.ref, "result")

    assert result.ref == result.primary_ref == published.ref
    assert result.component_kind is ComponentKind.COMPILED_MEMORY
    assert result.files["memory.gds"].read_text() == "layout"
    assert trace.package_downloads == 1
    assert trace.source_clones == 0
    with pytest.raises(NotFound):
        consumer.get_result(published.ref, "netlist")


def test_locked_upstream_keeps_its_exact_primary_after_republication(env: Sandbox) -> None:
    first = env.publish(LocalRecord(_CPU, component_kind=ComponentKind.HARD_MACRO))
    relative = _stage_recipe(env, "old-synth", _NETLIST, upstream={"rtl": _CPU})
    second = env.publish(LocalRecord(_CPU, {"edition": 2}, component_kind=ComponentKind.HARD_MACRO))
    old_result = relative.publish(env.catalog)
    current = _stage_recipe(env, "new-synth", _NETLIST, upstream={"rtl": second.ref})
    new_result = current.publish(env.catalog)

    assert first.ref != second.ref
    assert old_result.primary_ref == first.ref
    assert new_result.primary_ref == second.ref
    assert old_result.component_kind is ComponentKind.HARD_MACRO
    with pytest.raises(InvalidPackage):
        relative.publish(env.catalog, dependencies=(second.ref,))
    with pytest.raises(InvalidPackage):
        relative.publish(env.catalog, dependencies=())
    consumer = env.new_catalog()
    for primary, result, text in (
        (first, old_result, "old-synth"),
        (second, new_result, "new-synth"),
    ):
        with trace_operations() as trace:
            selected = consumer.get_result(primary.ref, "netlist")
        assert selected.ref == result.ref
        assert selected.files["stage.txt"].read_text() == text
        assert trace.package_downloads == 1
        assert Graph(consumer, selected.ref).requirements == (primary.ref,)


def test_upstream_stages_share_one_primary_despite_other_component_dependencies(
    env: Sandbox,
) -> None:
    library = env.publish(
        LocalRecord(Ref("demo.techlib.tech.library/1.0"), component_kind=ComponentKind.TECHLIB)
    )
    main = env.publish(
        LocalRecord(_CPU, component_kind=ComponentKind.HARD_MACRO), dependencies=(library.ref,)
    )
    scripts = env.publish(LocalRecord(Ref("demo.backend-scripts/1.0")))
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

    result = consumer.get_result(main.ref, "result")

    assert result.ref == route.ref
    assert result.primary_ref == main.ref
    assert result.component_kind is ComponentKind.HARD_MACRO
    assert consumer.info(main.ref).primary_ref == main.ref
    with pytest.raises(NotFound):
        consumer.get_result(library.ref, "result")


def test_ordinary_dependency_is_not_component_lineage(env: Sandbox) -> None:
    main = env.publish(LocalRecord(_CPU, component_kind=ComponentKind.HARD_MACRO))
    unrelated = env.publish(LocalRecord(_NETLIST), dependencies=(main.ref,))
    consumer = env.new_catalog()

    assert consumer.info(unrelated.ref).primary_ref is None
    with pytest.raises(NotFound):
        consumer.get_result(main.ref, "netlist")
    with pytest.raises(InvalidPackage):
        consumer.get_result(unrelated.ref, "netlist")
    with pytest.raises(InvalidPackage):
        consumer.get_result(_CPU, "netlist")


def test_stage_publication_pins_private_inputs(env: Sandbox) -> None:
    primary = env.publish(LocalRecord(_CPU, component_kind=ComponentKind.HARD_MACRO))
    scripts = Ref("demo.backend-scripts/1.0")
    original = env.publish(LocalRecord(scripts, {"edition": 1}))
    recipe = _stage_recipe(
        env, "synth", _NETLIST, upstream={"rtl": primary.ref}, requires=(scripts,)
    )
    assert recipe.dependency_packages(env.catalog)[scripts].ref == original.ref
    newer = env.publish(LocalRecord(scripts, {"edition": 2}))

    with pytest.raises(InvalidPackage, match="disagrees with locked"):
        recipe.publish(env.catalog, dependencies=(primary.ref, newer.ref))
    with pytest.raises(InvalidPackage, match="must publish its declared dependencies"):
        recipe.publish(env.catalog, dependencies=(primary.ref,))
    result = recipe.publish(env.catalog)

    assert set(Graph(env.new_catalog(), result.ref).requirements) == {primary.ref, original.ref}


def test_stage_publication_allows_retry_and_rejects_a_different_result(env: Sandbox) -> None:
    main = env.publish(LocalRecord(_CPU, component_kind=ComponentKind.HARD_MACRO))
    recipe = _stage_recipe(env, "synth", _NETLIST, upstream={"rtl": main.ref})
    first = recipe.publish(env.catalog)
    other = env.new_catalog()
    assert recipe.publish(other).ref == first.ref

    record = recipe.record
    record.files["stage.txt"].write_text("different result")
    with trace_operations() as trace, pytest.raises(Conflict, match="already published"):
        recipe.publish(other, record=record)
    assert not any(command[0] == "upload" for command in trace.commands)

    consumer = env.new_catalog()
    assert consumer.search_refs(SearchQuery(type="netlist"), all_revisions=True) == (first.ref,)
    result = consumer.get_result(main.ref, "netlist")
    assert result.ref == first.ref
    assert result.files["stage.txt"].read_text() == "synth"
    with pytest.raises(InvalidPackage):
        consumer.get_result(first.ref, "netlist")


def test_reader_rejects_ambiguous_results_already_in_registry(
    env: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    main = env.publish(LocalRecord(_CPU, component_kind=ComponentKind.HARD_MACRO))
    recipe = _stage_recipe(env, "synth", _NETLIST, upstream={"rtl": main.ref})
    first = recipe.publish(env.catalog)
    record = recipe.record
    record.payload = {"edition": 2}
    record.files["stage.txt"].write_text("another result published by an older client")
    with monkeypatch.context() as legacy:
        legacy.setattr(env.catalog, "_check_result_publication", lambda *_: None)
        second = recipe.publish(env.catalog, record=record)
    assert first.ref != second.ref

    with trace_operations() as trace, pytest.raises(Conflict, match="Multiple 'netlist' results"):
        env.new_catalog().get_result(main.ref, "netlist")
    assert trace.package_downloads == 0


def test_primary_can_reserve_its_own_result_type(env: Sandbox) -> None:
    primary = env.publish(
        LocalRecord(
            Ref("demo.sram.mem.result/1.0"),
            component_kind=ComponentKind.COMPILED_MEMORY,
        )
    )
    recipe = _stage_recipe(
        env,
        "layout",
        Ref("demo.sram.be.result/1.0"),
        upstream={"compiled": primary.ref},
    )

    with pytest.raises(Conflict, match="already published"):
        recipe.publish(env.catalog)
    assert env.new_catalog().get_result(primary.ref, "result").ref == primary.ref


@pytest.mark.parametrize("mix_inputs", [False, True])
def test_publication_rejects_an_upstream_from_another_component(
    env: Sandbox, *, mix_inputs: bool
) -> None:
    cpu = env.publish(LocalRecord(_CPU, component_kind=ComponentKind.HARD_MACRO))
    dma = env.publish(LocalRecord(Ref("demo.dma/1.0"), component_kind=ComponentKind.HARD_MACRO))
    upstream = {"dma": dma.ref}
    if mix_inputs:
        upstream["cpu"] = cpu.ref
    recipe = _stage_recipe(env, "synth", _NETLIST, upstream=upstream)

    with pytest.raises(InvalidPackage):
        recipe.publish(env.catalog)

    assert not env.catalog.search_refs(SearchQuery(component="cpu", type="netlist"))


@pytest.mark.parametrize("downstream", [False, True])
def test_publication_requires_immutable_inputs_even_with_an_exact_revision(
    env: Sandbox, monkeypatch: pytest.MonkeyPatch, *, downstream: bool
) -> None:
    primary = env.publish(LocalRecord(_CPU, component_kind=ComponentKind.HARD_MACRO))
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
    library = env.publish(LocalRecord(technology, component_kind=ComponentKind.TECHLIB))
    primary = env.publish(
        LocalRecord(_CPU, component_kind=ComponentKind.HARD_MACRO), dependencies=(library.ref,)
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
    with pytest.raises(Conflict, match="overridden by an editable package"):
        env.catalog.get_result(published.ref, "result")
