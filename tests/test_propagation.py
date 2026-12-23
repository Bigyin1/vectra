"""Conan owns configuration selection, binary identity and shared build dependencies."""

from pathlib import Path

import pytest

from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from vectra._internal.conan.lockfile import create_lockfile
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.records import Ref
from vectra.api.runtime import Package
from vectra.testing import LocalServer

pytestmark = pytest.mark.conan_remote


def _recipe(directory: Path, name: str, *inputs: str, fields: str = "") -> Path:
    directory = directory / name
    directory.mkdir(exist_ok=True, parents=True)
    path = directory / "conanfile.py"
    declarations = "\n".join(f"        yield Input({item})" for item in inputs)
    path.write_text(f"""from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Package

class Recipe(PackageRecipe):
    name = "{name}"
    version = "1.0"
    {fields}
    @classmethod
    def resolve_inputs(cls):
{declarations or "        return ()"}
""")
    return path


def test_changing_shared_options_requires_another_binary(catalog: Catalog, tmp_path: Path) -> None:
    lib = _recipe(
        tmp_path,
        "cells",
        fields='options = {"tracks": ["7", "9"]}\n    default_options = {"tracks": "7"}',
    )
    catalog.prepare(locked_recipe(catalog, lib)).publish()
    path = _recipe(
        tmp_path,
        "layout",
        '"cells/1.0", Package, "runtime"',
        fields='artifacts = {"gds": "/shared/layout.gds"}\n    external_names = frozenset({"gds"})',
    )
    layout = catalog.prepare(locked_recipe(catalog, path)).publish()
    assert catalog.get(layout.ref).files["gds"] == Path("/shared/layout.gds")
    consumer = _recipe(
        tmp_path,
        "chip",
        '"layout/1.0", Package, "build"',
        fields='default_options = {"cells/*:tracks": "9"}',
    )
    create_lockfile(catalog._client, consumer)
    with pytest.raises(InvalidPackage, match=r"Missing Conan binary for layout/1.0#"):
        catalog.prepare(catalog.read_recipe(consumer))


@pytest.mark.parametrize("scope", ["runtime", "build"])
def test_publish_rejects_missing_input_archive_before_export(
    catalog: Catalog, tmp_path: Path, scope: str
) -> None:
    cells = _recipe(
        tmp_path,
        "cells",
        fields=(
            'options = {"tracks": ["7", "9"]}\n    default_options = {"tracks": "7"}'
            '\n    artifacts = {"lib": "file.lib"}'
        ),
    )
    (cells.parent / "file.lib").write_text("only seven tracks")
    catalog.prepare(locked_recipe(catalog, cells)).publish()
    path = _recipe(
        tmp_path,
        "chip--rtl",
        f'"cells/1.0", Package, "{scope}"',
        fields='default_options = {"cells/*:tracks": "9"}',
    )
    execution = catalog.prepare(locked_recipe(catalog, path))
    with (
        trace_operations() as trace,
        pytest.raises(
            InvalidPackage,
            match=r"Cannot publish chip--rtl/1.0.*Missing Conan binary for cells/1.0#.*tracks.*9",
        ),
    ):
        execution.run_and_publish()
    assert trace.installs == trace.package_downloads == 0
    assert all(command[0] != "export-pkg" for command in trace.commands)


def test_build_diamond_resolves_each_recipe_once(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path
) -> None:
    def publish(name: str, *deps: str) -> Ref:
        path = _recipe(
            tmp_path,
            name,
            *(f'"{dep}/1.0", Package, "build"' for dep in deps),
            fields='artifacts = {"result": "result.txt"}',
        )
        (path.parent / "result.txt").write_text(name)
        return catalog.prepare(locked_recipe(catalog, path)).publish().ref

    leaf = publish("cells")
    previous: tuple[str, ...] = ("cells",)
    for level in range(3):
        pair = (f"left{level}", f"right{level}")
        for name in pair:
            publish(name, *previous)
        previous = pair
    top = publish("layout", *previous)
    reader = Catalog(conan_server.configure(tmp_path / "cold"))
    with trace_operations() as trace:
        graph = reader.resolve(top)
        assert len(graph._resolved.native.nodes) == 9  # consumer, layout, six stages, cells
        assert not graph.dependencies()
        assert graph._built_from(top, leaf, direct=False)
        assert not graph._built_from(top, leaf, direct=True)
        assert graph.topological_refs == (top,)
        assert graph.get()[0].files["result"].read_text() == "layout"
    assert trace.recipe_downloads == 8
    assert trace.downloaded_packages == ("layout",)
    assert trace.installs == 0
    _check_diamond_history(reader, top, leaf)


def _check_diamond_history(reader: Catalog, top: Ref, leaf: Ref) -> None:
    ctx = reader.context(top)
    with trace_operations() as inspect:
        inputs = ctx.build_dependencies(top)
        assert tuple(inputs) == ("left2", "right2")
        ordered = inputs.topological()
        assert len(ordered) == 7
        assert ordered[0].ref == leaf
        assert tuple(inputs.subgraph(inputs["left2"])) == ("left1", "right1")
        assert tuple(ctx.build_dependencies(inputs["left2"])) == ("left1", "right1")
        assert ctx.built_from(inputs["left2"], ordered[0])
        assert inputs["left2"].file_names == ("result",)
        assert not inputs["left2"].files
        with pytest.raises(InvalidPackage, match="metadata-only"):
            inputs.direct(prefetch=True)
        dag = inputs.graph()
        assert dag.dependencies() == inputs.direct()
        assert len(dag.dependencies(inputs["left2"])) == 2
        assert len(inputs.topological(stop_at=lambda pkg: pkg.ref.package_name.endswith("1"))) == 4
    assert not inspect.commands
    assert inspect.materializations == inspect.package_downloads == 0


def test_build_version_conflict_stops_native_lock(catalog: Catalog, tmp_path: Path) -> None:
    cells = _recipe(tmp_path, "cells")
    catalog.prepare(locked_recipe(catalog, cells)).publish()
    layout = _recipe(tmp_path, "layout", '"cells/1.0", Package, "build"')
    catalog.prepare(locked_recipe(catalog, layout)).publish()
    cells.write_text(cells.read_text().replace("1.0", "2.0"))
    catalog.prepare(locked_recipe(catalog, cells)).publish()
    chip = _recipe(
        tmp_path, "chip", '"layout/1.0", Package, "build"', '"cells/2.0", Package, "runtime"'
    )
    with pytest.raises(Conflict, match="cells"):
        create_lockfile(catalog._client, chip)


def test_native_options_reach_derived_ids_and_selected_archive(
    catalog: Catalog, tmp_path: Path
) -> None:
    cells = _recipe(
        tmp_path,
        "cells",
        fields='options = {"tracks": ["7", "9"]}\n    default_options = {"tracks": "7"}',
    )
    logic = _recipe(
        tmp_path,
        "aa-logic",
        '"cells/1.0", Package, "runtime"',
        fields='artifacts = {"netlist": "netlist.v"}',
    )
    profile = catalog._client.home / "profiles/default"
    original = profile.read_text()
    variants = []
    for tracks in ("7", "9"):
        profile.write_text(original + f"\n[options]\ncells/*:tracks={tracks}\n")
        catalog.prepare(locked_recipe(catalog, cells)).publish()
        (logic.parent / "netlist.v").write_text(tracks)
        variants.append(catalog.prepare(locked_recipe(catalog, logic)).publish())
    profile.write_text(original)
    assert variants[0].ref == variants[1].ref
    assert variants[0].package_id != variants[1].package_id

    # Resolving the second input in isolation would fall back to seven tracks.
    path = _recipe(
        tmp_path,
        "chip",
        '"cells/1.0", Package, "runtime", options={"tracks": "9"}',
        '"aa-logic/1.0", Package, "build"',
    )
    execution = catalog.prepare(locked_recipe(catalog, path))
    selected = execution.context.build_inputs["aa-logic"]
    assert selected.package_id == variants[1].package_id
    with trace_operations() as trace:
        execution.context.materialize([selected])
        assert selected.file("netlist").read_text() == "9"
    assert not trace.commands
    released = execution.publish()
    graph = catalog.resolve(released.ref)
    assert graph.record.package_id == released.package_id
    assert graph.options(Ref("cells/1.0")) == {"tracks": "9"}
    assert graph._built_from(released.ref, selected, direct=True)


def test_get_downloads_only_the_requested_archive(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path
) -> None:
    for name in ("library", "design"):
        inputs = () if name == "library" else ('"library/1.0", Package, "runtime"',)
        path = _recipe(tmp_path, name, *inputs, fields='artifacts = {"data": "data.txt"}')
        (path.parent / "data.txt").write_text(name)
        catalog.prepare(locked_recipe(catalog, path)).publish()
    reader = Catalog(conan_server.configure(tmp_path / "consumer"))
    with trace_operations() as trace:
        assert reader.get("design/1.0").files["data"].read_text() == "design"
    assert trace.recipe_downloads == 2
    assert trace.downloaded_packages == ("design",)


def test_option_changes_reach_the_end_of_a_build_chain(catalog: Catalog, tmp_path: Path) -> None:
    cells = _recipe(
        tmp_path,
        "cells",
        fields='options = {"tracks": ["7", "9"]}\n    default_options = {"tracks": "7"}',
    )
    synth = _recipe(tmp_path, "synth", '"cells/1.0", Package, "build"')
    layout = _recipe(tmp_path, "layout", '"synth/1.0", Package, "build"')
    profile = catalog._client.home / "profiles/default"
    original = profile.read_text()
    releases = []
    for tracks in ("7", "9"):
        profile.write_text(original + f"\n[options]\ncells/*:tracks={tracks}\n")
        results = tuple(
            catalog.prepare(locked_recipe(catalog, path)).publish()
            for path in (cells, synth, layout)
        )
        releases.append(results)
        ctx = catalog.context(results[-1].ref)
        assert not ctx.dependencies
        assert ctx.built_from(ctx.ref, Package(results[0]))
    for first, second in zip(*releases, strict=True):
        assert first.ref == second.ref
        assert first.package_id != second.package_id
    assert not ctx.built_from(ctx.ref, Package(releases[0][0]))


def test_two_stages_disagree_on_recipe_revision(catalog: Catalog, tmp_path: Path) -> None:
    for stage in ("synth", "scan"):
        memory = _recipe(tmp_path, "memory", fields=f'payload = "{stage}"')
        revision = catalog.prepare(locked_recipe(catalog, memory)).publish().ref
        path = _recipe(tmp_path, stage, f'"{revision}", Package, "build"')
        catalog.prepare(locked_recipe(catalog, path)).publish()
    route = _recipe(
        tmp_path,
        "route",
        '"synth/1.0", Package, "build"',
        '"scan/1.0", Package, "build"',
    )
    with pytest.raises(Conflict, match="memory"):
        create_lockfile(catalog._client, route)
