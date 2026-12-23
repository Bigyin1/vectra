"""Selection and traversal boundaries in one resolved dependency graph."""

from pathlib import Path

import pytest

from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.runtime import Artifact, Dependencies, DependencyGraph, Interface, Package
from vectra.testing import LocalServer

pytestmark = pytest.mark.conan_remote


class LayoutMixin:
    layout = Artifact()


class Cell(LayoutMixin, Interface):
    id = "test.cell"
    version = "1.0"


class Memory(LayoutMixin, Interface):
    id = "test.memory"
    version = "1.0"


def _publish_layout(env: Sandbox, name: str, result: type[Package]) -> Ref:
    path = env.root / name / "conanfile.py"
    path.parent.mkdir()
    (path.parent / "view.gds").write_text(name)
    path.write_text(f"""from tests.test_dependency_traversal import {result.__name__}
from vectra.api.recipes import PackageRecipe

class Recipe(PackageRecipe):
    name = "{name}"
    version = "1.0"
    result = {result.__name__}
    artifacts = {{"layout": "view.gds"}}
""")
    return env.catalog.prepare(locked_recipe(env.catalog, path)).publish().ref


def _has_layout(package: Package) -> bool:
    assert not package.files
    return package.has_interface(Cell) or package.has_interface(Memory)


def test_direct_selects_immediate_inputs_before_download(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    leaf = _publish_layout(env, "nested", Cell)
    cell = _publish_layout(env, "cell", Cell)
    memory = _publish_layout(env, "memory", Memory)
    parent = env.publish(env.package(Ref("parent/1.0")), dependencies=(leaf,))
    top = env.publish(env.package(Ref("top/1.0")), dependencies=(parent.ref, memory, cell))
    deps = Catalog(conan_server.configure(tmp_path / "consumer")).context(top.ref).dependencies

    with trace_operations() as inspect:
        inputs = deps.direct(metadata_only=True)
        assert tuple(p.ref.package_name for p in inputs) == tuple(deps)
        assert {p.ref for p in inputs} == {cell, memory, parent.ref}
        assert not deps.direct(interface=Cell, select=lambda p: not _has_layout(p))
        assert all(not p.files for p in inputs)
        assert {p.ref for p in deps.direct(select=_has_layout, metadata_only=True)} == {
            cell,
            memory,
        }
    assert not inspect.commands

    with trace_operations() as fetch:
        (view,) = deps.direct(interface=Cell)
        assert isinstance(view, Cell) and view.layout.read_text() == "cell"
        assert view is deps.one(Cell)
        assert all(not p.files for p in deps.direct(metadata_only=True))
    assert fetch.downloaded_packages == ("cell",)


@pytest.mark.parametrize("single_first", [False, True])
def test_single_request_does_not_fetch_a_pending_group(
    conan_server: LocalServer, tmp_path: Path, single_first: bool
) -> None:
    env = Sandbox(conan_server, tmp_path)
    cells = tuple(_publish_layout(env, name, Cell) for name in ("left", "right"))
    top = env.publish(env.package(Ref("top/1.0")), dependencies=cells)
    deps = Catalog(conan_server.configure(tmp_path / "consumer")).context(top.ref).dependencies
    with trace_operations() as trace:
        if single_first:
            left = deps.one(Cell, name="left")
            views = deps.all(Cell)
        else:
            views = deps.all(Cell)
            left = deps.one(Cell, name="left")
        assert tuple(p.ref for p in views) == cells
        assert left is views[0]
        assert not trace.commands
        assert left.layout.read_text() == "left"
        assert trace.downloaded_packages == ("left",)
        assert views[1].layout.read_text() == "right"
        assert list(trace.downloaded_packages) == ["left", "right"]


def test_query_checks_all_reader_versions_before_fetching_files(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    class NewCell(Cell):
        id = "test.cell"
        version = "2.0"

    env = Sandbox(conan_server, tmp_path)
    cell = _publish_layout(env, "cell", Cell)
    memory = _publish_layout(env, "memory", Memory)
    top = env.publish(env.package(Ref("top/1.0")), dependencies=(memory, cell))
    deps = Catalog(conan_server.configure(tmp_path / "consumer")).context(top.ref).dependencies

    with trace_operations() as trace:
        with pytest.raises(InvalidPackage, match=r"NewCell expects 2\.0"):
            deps.topological(interface=NewCell)
        with pytest.raises(InvalidPackage, match=r"NewCell expects 2\.0"):
            deps.direct(interface=NewCell)
        assert not trace.commands
        assert trace.package_downloads == 0
        assert all(type(item) is Package for item in deps.topological(metadata_only=True))

    with trace_operations() as lazy:
        assert len(deps.topological()) == len(deps.direct()) == 2
        assert not lazy.commands
    with trace_operations() as retry:
        assert len(deps.topological(prefetch=True)) == 2
    assert retry.materializations == 1
    assert sorted(retry.downloaded_packages) == ["cell", "memory"]


def test_select_does_not_prune_and_stop_at_preserves_shared_paths(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    shared = _publish_layout(env, "shared", Cell)
    private = _publish_layout(env, "private", Memory)
    left = env.publish(env.package(Ref("left/1.0")), dependencies=(shared, private))
    right = env.publish(env.package(Ref("right/1.0")), dependencies=(shared,))
    top = env.publish(env.package(Ref("top/1.0")), dependencies=(left.ref, right.ref))
    deps = Catalog(conan_server.configure(tmp_path / "consumer")).context(top.ref).dependencies

    with trace_operations() as trace:
        views = deps.topological(select=_has_layout, metadata_only=True)
        assert {item.ref for item in views} == {shared, private}
        assert len(deps.topological(metadata_only=True)) == 4
        assert len(deps.topological(interface=Cell, metadata_only=True)) == 1
        assert all(item.has_output("layout") and item.file_names for item in views)
        refs = [
            item.ref
            for item in deps.topological(stop_at=lambda p: p.ref == left.ref, metadata_only=True)
        ]
        assert set(refs) == {shared, left.ref, right.ref}
        assert refs.index(shared) < refs.index(right.ref)
        with pytest.raises(InvalidPackage, match="direct runtime input"):
            deps.subgraph(views[0])
    assert not trace.commands

    with trace_operations() as selected:
        (cell,) = deps.topological(
            interface=Cell, select=_has_layout, stop_at=lambda p: p.ref == left.ref
        )
        assert isinstance(cell, Cell) and cell.layout.read_text() == "shared"
    assert selected.downloaded_packages == ("shared",)
    with trace_operations() as repeat:
        assert deps.subgraph(deps["right"])["shared"].files == cell.files
        assert deps.topological(interface=Cell, select=lambda p: p.ref == shared) == (cell,)
        assert deps.topological(select=lambda _: False) == ()
    assert not repeat.commands


def test_dependency_graph_cuts_only_the_selected_edge(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    leaf = _publish_layout(env, "nested", Cell)
    left = env.publish(env.package(Ref("left/1.0")), dependencies=(leaf,))
    right = env.publish(env.package(Ref("right/1.0")), dependencies=(leaf,))
    top = env.publish(env.package(Ref("top/1.0")), dependencies=(left.ref, right.ref))
    deps = env.new_catalog().context(top.ref).dependencies
    with trace_operations() as trace:
        assert isinstance(deps, Dependencies)
        graph = deps.graph(stop_at=lambda p: p.ref == left.ref)
        assert isinstance(graph, DependencyGraph)
        nodes = {node.ref: node for node in graph.topological()}
        assert next(iter(nodes)) == leaf
        assert {item.ref for item in graph.dependencies()} == {left.ref, right.ref}
        assert graph.dependencies(nodes[left.ref]) == ()
        assert graph.dependencies(nodes[right.ref]) == (nodes[leaf],)
        filtered = deps.graph(select=lambda p: p.ref != leaf)
        assert not filtered.dependencies(nodes[right.ref])
        with pytest.raises(InvalidPackage, match="not a node"):
            filtered.dependencies(nodes[leaf])
        assert not trace.commands


def test_groups_are_local_to_direct_edges(catalog: Catalog, tmp_path: Path) -> None:
    from tests.fixture_catalog import FIXTURE_RECIPE
    from tests.fixture_publication import publish
    from vectra._internal.publication import PackageInput

    child = publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("leaf/1.0")))
    publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("logic/1.0")), dependencies=(child.ref,))
    publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("tools/1.0")))
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Package
class Recipe(PackageRecipe):
    name = "top"
    version = "1.0"
    @classmethod
    def resolve_inputs(cls):
        yield Input("logic/1.0", Package, "runtime", group="design")
        yield Input("tools/1.0", Package, "runtime", group="tools")
""")
    execution = catalog.prepare(locked_recipe(catalog, path))
    deps = execution.context.dependencies
    design = deps.group("design")
    assert tuple(design) == ("logic",)
    assert [p.ref.package_name for p in design.topological()] == ["leaf", "logic"]
    assert tuple(deps.group("tools")) == ("tools",)
    assert not deps.group("unknown")
    assert not deps.subgraph(deps["logic"]).group("design")
    with pytest.raises(InvalidPackage, match="Already restricted"):
        design.group("tools")
    with pytest.raises(InvalidPackage, match="non-empty"):
        deps.group("")
    with pytest.raises(InvalidPackage, match="metadata_only"):
        deps.direct(metadata_only=True, prefetch=True)
    release = catalog.context(execution.publish().ref)
    assert not release.dependencies.group("design")
    assert set(release.dependencies) == {"logic", "tools"}
