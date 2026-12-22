"""Pin choices along one transformation chain and isolate independent chains."""

from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.conan.lockfile import create_lockfile
from vectra._internal.conan.metadata import documents
from vectra._internal.packages.history import History, Pin
from vectra._internal.packages.metadata import InterfaceData
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.records import Ref
from vectra.api.runtime import Interface, Package
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer
from vectra.tools.cli import add_tree_command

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


def _publish_stages(catalog: Catalog, tmp_path: Path, cpu: Ref) -> None:
    rtl = _recipe(
        tmp_path,
        "soc--rtl",
        '"helper/1.0", Package, "runtime"',
        '"cpu--pnr/2.0", Package, "dev", pin=True',
    )
    recipe = locked_recipe(catalog, rtl)
    assert str(cpu) in recipe.lockfile.read_text()
    run = catalog.prepare(recipe)
    assert not run.context.dev_inputs
    assert tuple(run.context.dependencies) == ("helper",)
    assert catalog.prepare(recipe, dev=True).context.dev_inputs["cpu--pnr"].ref == cpu
    run.publish()
    for name, previous in [("soc--dft", "soc--rtl"), ("soc--synth", "soc--dft")]:
        path = _recipe(tmp_path, name, f'"{previous}/1.0", Package, "build", inherit_pins=True')
        catalog.prepare(locked_recipe(catalog, path)).publish()


def test_pnr_pin_survives_private_stages_without_exposing_files(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    cpu = env.publish(env.package(Ref("cpu--pnr/2.0"), files={"cpu.gds": "layout"}))
    env.publish(env.package(Ref("cpu--pnr/3.0")))
    helper = env.publish(env.package(Ref("helper/1.0")))
    _publish_stages(env.catalog, tmp_path, cpu.ref)
    reader = env.new_catalog()
    with trace_operations() as trace:
        context = reader.context(Ref("soc--synth/1.0"))
        assert not context.dependencies and not context.build_inputs and not context.dev_inputs
        assert trace.recipe_downloads == 4
        assert trace.package_downloads == 0
    pnr = _recipe(
        tmp_path,
        "soc--pnr",
        '"soc--synth/1.0", Package, "build", inherit_pins=True',
        '"cpu--pnr/3.0", Package, "build"',
    )
    with pytest.raises(
        Conflict, match=r"soc--synth/1.0.*cpu--pnr/2.0.*soc--pnr/1.0.*cpu--pnr/3.0"
    ) as conflict:
        create_lockfile(reader._client, pnr)
    assert "soc--dft/1.0" in str(conflict.value)
    assert "soc--rtl/1.0" in str(conflict.value)
    assert not pnr.with_name("conan.lock").exists()
    pnr.write_text(pnr.read_text().replace("cpu--pnr/3.0", "cpu--pnr/2.0"))
    create_lockfile(reader._client, pnr)
    lock = pnr.with_name("conan.lock").read_text()
    assert str(cpu.ref) in lock and str(helper.ref) in lock
    assert "soc--rtl/" in lock and "soc--dft/" in lock
    context = reader.prepare(reader.read_recipe(pnr)).context
    with trace_operations() as query:
        context.require_pinned_inputs(Package)
    assert query.package_downloads == query.installs == 0
    build = context.build_inputs
    assert [item.ref.package_name for item in build.direct(metadata_only=True)] == [
        "soc--synth",
        "cpu--pnr",
    ]
    assert build["cpu--pnr"].file("cpu.gds").read_text() == "layout"
    assert {item.ref.package_name for item in build.topological()} == {"soc--synth", "cpu--pnr"}


def test_shared_rtl_conflicts_but_independent_layouts_can_coexist(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    for name, version in (("cpu", "1.0"), ("gpu", "2.0")):
        for resource in ("techlib", "sram", "fpu--pnr"):
            env.publish(env.package(Ref(f"{resource}/{version}")))
        rtl = _recipe(
            tmp_path,
            f"{name}--rtl",
            f'"techlib/{version}", Package, "runtime", pin=True',
            f'"sram/{version}", Package, "runtime", pin=True',
            f'"fpu--pnr/{version}", Package, "dev", pin=True',
        )
        env.catalog.prepare(locked_recipe(env.catalog, rtl)).publish()
        path = _recipe(
            tmp_path, f"{name}--pnr", f'"{name}--rtl/1.0", Package, "build", inherit_pins=True'
        )
        env.catalog.prepare(locked_recipe(env.catalog, path)).publish()
    sim = _recipe(
        tmp_path, "sim", '"cpu--rtl/1.0", Package, "runtime"', '"gpu--rtl/1.0", Package, "runtime"'
    )
    with pytest.raises(Conflict, match=r"techlib|sram"):
        create_lockfile(env.catalog._client, sim)
    path = _recipe(
        tmp_path, "soc", '"cpu--pnr/1.0", Package, "build"', '"gpu--pnr/1.0", Package, "build"'
    )
    recipe = locked_recipe(env.catalog, path)
    lock = recipe.lockfile.read_text()
    assert "techlib/" in lock and "sram/" in lock and "fpu--pnr/" not in lock
    ctx = env.catalog.prepare(recipe).context
    assert {item.ref.package_name for item in ctx.build_inputs.topological()} == {
        "cpu--pnr",
        "gpu--pnr",
    }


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
        '"cells/1.0", Package, "runtime", pin=True',
        fields='artifacts = {"gds": "/shared/layout.gds"}\n    external_names = frozenset({"gds"})',
    )
    layout = catalog.prepare(locked_recipe(catalog, path)).publish()
    profile = catalog._client.home / "profiles/default"
    original = profile.read_text()
    profile.write_text(original + "\n[options]\ncells/*:tracks=9\n")
    catalog.prepare(locked_recipe(catalog, lib)).publish()
    profile.write_text(original)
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


def test_inherited_pin_checks_package_id_during_lock_and_prepare(
    catalog: Catalog, tmp_path: Path
) -> None:
    lib = _recipe(
        tmp_path,
        "cells",
        fields='options = {"tracks": ["7", "9"]}\n    default_options = {"tracks": "7"}',
    )
    profile = catalog._client.home / "profiles/default"
    initial = profile.read_text()
    profile.write_text(initial + "\n[options]\ncells/*:tracks=9\n")
    catalog.prepare(locked_recipe(catalog, lib)).publish()
    profile.write_text(initial)
    source = _recipe(
        tmp_path,
        "chip--rtl",
        '"cells/1.0", Package, "runtime", pin=True',
        fields='default_options = {"cells/*:tracks": "9"}',
    )
    catalog.prepare(locked_recipe(catalog, source)).publish()
    layout = _recipe(
        tmp_path, "chip--route", '"chip--rtl/1.0", Package, "build", inherit_pins=True'
    )
    catalog.prepare(locked_recipe(catalog, layout)).publish()
    chip = _recipe(
        tmp_path,
        "chip",
        '"chip--route/1.0", Package, "build"',
        fields='default_options = {"cells/*:tracks": "9"}',
    )
    assert "chip--route" in catalog.prepare(locked_recipe(catalog, chip)).context.build_inputs
    consumer = _recipe(
        tmp_path,
        "chip--consumer",
        '"chip--route/1.0", Package, "build", inherit_pins=True',
        '"cells/1.0", Package, "build"',
    )
    with pytest.raises(
        Conflict, match=r"chip--route/1.0.*cells/1.0#.*chip--consumer/1.0.*cells/1.0#"
    ):
        create_lockfile(catalog._client, consumer)
    profile.write_text(initial + "\n[options]\ncells/*:tracks=9\n")
    create_lockfile(catalog._client, consumer)
    profile.write_text(initial)
    with pytest.raises(Conflict, match="cells"):
        catalog.prepare(catalog.read_recipe(consumer))
    previous = consumer.with_name("conan.lock").read_bytes()
    with pytest.raises(Conflict, match="cells"):
        create_lockfile(catalog._client, consumer, update=True)
    assert consumer.with_name("conan.lock").read_bytes() == previous


def test_two_stages_disagree_on_recipe_revision(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    for name in ("soc--synth", "soc--scan"):
        package = env.package(Ref("memory/1.0"))
        package.tags = (name,)
        revision = env.publish(package).ref
        path = _recipe(tmp_path, name, f'"{revision}", Package, "build", pin=True')
        env.catalog.prepare(locked_recipe(env.catalog, path)).publish()
    route = _recipe(
        tmp_path,
        "soc--route",
        '"soc--synth/1.0", Package, "build", inherit_pins=True',
        '"soc--scan/1.0", Package, "build", inherit_pins=True',
    )
    with pytest.raises(Conflict, match=r"soc--synth/1.0.*memory/1.0#.*soc--scan/1.0.*memory/1.0#"):
        create_lockfile(env.catalog._client, route)


@pytest.mark.parametrize(
    ("consumer", "source", "scope"),
    [
        ("soc--rtl", "soc--other", "runtime"),
        ("soc--rtl", "soc--other", "dev"),
        ("soc--rtl", "soc-extra--rtl", "build"),
        ("soc--rtl", "soc", "build"),
        ("design", "layout", "build"),
        ("design--pnr", "design--rtl", "build"),
    ],
)
def test_other_inputs_do_not_inherit_their_internal_pins(
    conan_server: LocalServer, tmp_path: Path, *, consumer: str, source: str, scope: str
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    for version in ("1.0", "2.0"):
        env.publish(env.package(Ref(f"fpu--pnr/{version}")))
    producer = _recipe(tmp_path, source, '"fpu--pnr/1.0", Package, "dev", pin=True')
    env.catalog.prepare(locked_recipe(env.catalog, producer)).publish()
    soc = _recipe(
        tmp_path,
        consumer,
        f'"{source}/1.0", Package, "{scope}", pin=True',
        '"fpu--pnr/2.0", Package, "dev", pin=True',
    )
    env.catalog.prepare(locked_recipe(env.catalog, soc)).publish()
    path = _recipe(
        tmp_path,
        "soc--pnr",
        f'"{consumer}/1.0", Package, "build", inherit_pins=True',
        '"fpu--pnr/2.0", Package, "build"',
    )
    lock = create_lockfile(env.catalog._client, path)
    assert "fpu--pnr/1.0" not in lock.read_text()
    assert "fpu--pnr/2.0" in lock.read_text()


def test_editable_input_still_checks_the_pinned_version(
    conan_server: LocalServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    cpu = env.publish(env.package(Ref("cpu--pnr/2.0")))
    env.publish(env.package(Ref("helper/1.0")))
    _publish_stages(env.catalog, tmp_path, cpu.ref)
    local = _recipe(tmp_path, "cpu--pnr")
    Workspace(env.catalog, tmp_path / "conanws.yml").add(local.parent)
    path = _recipe(
        tmp_path,
        "soc--pnr",
        '"soc--synth/1.0", Package, "build", inherit_pins=True',
        '"cpu--pnr/1.0", Package, "build"',
    )
    monkeypatch.chdir(path.parent)
    with pytest.raises(Conflict, match=r"cpu--pnr/2.0.*cpu--pnr/1.0"):
        env.catalog._client.graph(path)


def test_inherited_pin_checks_transitive_host_choices(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    cpu = env.publish(env.package(Ref("cpu--pnr/2.0")))
    other = env.publish(env.package(Ref("cpu--pnr/3.0")))
    env.publish(env.package(Ref("helper/1.0")))
    env.publish(env.package(Ref("bundle/1.0")), dependencies=(other.ref,))
    _publish_stages(env.catalog, tmp_path, cpu.ref)
    path = _recipe(
        tmp_path,
        "soc--pnr",
        '"soc--synth/1.0", Package, "build", inherit_pins=True',
        '"bundle/1.0", Package, "build"',
    )
    with pytest.raises(Conflict, match=r"soc--synth/1.0.*cpu--pnr/2.0.*cpu--pnr/3.0"):
        create_lockfile(env.catalog._client, path)


@pytest.mark.parametrize("scope", ["dev", "runtime", "build"])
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
        f'"cells/1.0", Package, "{scope}", pin=True',
        fields='default_options = {"cells/*:tracks": "9"}',
    )
    recipe = locked_recipe(catalog, path)
    with (
        trace_operations() as trace,
        pytest.raises(
            InvalidPackage,
            match=r"Missing Conan binary for cells/1.0#.*tracks.*9",
        ),
    ):
        catalog.prepare(recipe).run_and_publish()
    assert trace.installs == trace.package_downloads == 0
    assert all(command[0] != "export-pkg" for command in trace.commands)


def test_pinned_dev_runtime_closure_is_checked_by_conan(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    env.publish(env.package(Ref("cells/1.0")))
    cells = env.publish(env.package(Ref("cells/2.0")))
    env.publish(env.package(Ref("cpu--pnr/1.0")), dependencies=(cells.ref,))
    path = _recipe(
        tmp_path,
        "chip--rtl",
        '"cells/1.0", Package, "runtime"',
        '"cpu--pnr/1.0", Package, "dev", pin=True',
    )
    with pytest.raises(Conflict, match=r"cells/"):
        create_lockfile(env.catalog._client, path)


def _explain_pins(catalog: Catalog, path: Path) -> str:
    app = typer.Typer(callback=lambda: None)
    add_tree_command(app, catalog_factory=lambda _: catalog)
    with trace_operations() as trace:
        result = CliRunner().invoke(app, ["tree", "--explain-pins", "--recipe", str(path)])
    assert result.exit_code == 0, (result.output, result.exception)
    assert trace.installs == trace.package_downloads == 0
    return result.stdout.split("Pinned dependencies", 1)[1]


def test_tree_explains_published_diamond_once(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    cpu = env.publish(env.package(Ref("cpu--pnr/2.0")))
    env.publish(env.package(Ref("helper/1.0")))
    _publish_stages(env.catalog, tmp_path, cpu.ref)
    pnr = _recipe(
        tmp_path,
        "soc--pnr",
        '"soc--synth/1.0", Package, "build", inherit_pins=True',
        '"soc--dft/1.0", Package, "build", inherit_pins=True',
    )
    env.catalog.prepare(locked_recipe(env.catalog, pnr)).publish()
    path = _recipe(tmp_path, "report", '"soc--pnr/1.0", Package, "build", inherit_pins=True')
    locked_recipe(env.catalog, path)
    tree = _explain_pins(env.new_catalog(), path)
    assert "cpu--pnr/2.0" in tree and "soc--pnr/1.0" in tree and "soc--synth/1.0" in tree
    assert tree.count("soc--dft/1.0") == 2 and "soc--dft/1.0 (*)" in tree
    assert tree.count("soc--rtl/1.0") == tree.count("[declared here]") == 1


def test_tree_marks_incomplete_history(catalog: Catalog, tmp_path: Path) -> None:
    cpu = publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("cpu--pnr/2.0")))
    publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref("soc--rtl/1.0")),
        history=History(pins=(Pin(ref=cpu.ref, package_id="abc"),)),
    )
    path = _recipe(tmp_path, "soc--synth", '"soc--rtl/1.0", Package, "build", inherit_pins=True')
    locked_recipe(catalog, path)
    tree = _explain_pins(catalog, path)
    assert "soc--rtl/1.0" in tree and "Earlier history unavailable" in tree
    assert "[declared here]" not in tree


def test_inherited_pin_uses_interfaces_only(conan_server: LocalServer, tmp_path: Path) -> None:
    class Timing(Interface):
        id = "test.timing"
        version = "1.0"

    class Layout(Interface):
        id = "test.layout"
        version = "1.0"

    env = Sandbox(conan_server, tmp_path / "registry")
    cells = env.package(Ref("cells/1.0"))
    cells.tags = ("vendor.sram",)
    cells.interfaces = {Timing.id: InterfaceData(version="1.0")}
    env.publish(cells)
    rtl = _recipe(tmp_path, "design", '"cells/1.0", Package, "dev", pin=True')
    env.catalog.prepare(locked_recipe(env.catalog, rtl)).publish()
    synth = _recipe(tmp_path, "synth", '"design/1.0", Package, "build", inherit_pins=True')
    reader = env.new_catalog()
    with trace_operations() as trace:
        ctx = reader.prepare(locked_recipe(reader, synth)).context
        ctx.require_pinned_inputs(Layout)
        with pytest.raises(InvalidPackage, match=r"cells/1\.0"):
            ctx.require_pinned_inputs(Timing)
        assert trace.package_downloads == 0


@pytest.mark.parametrize("scope", ["build", "runtime"])
def test_direct_input_options_select_binary_and_preserve_recipe(
    catalog: Catalog, tmp_path: Path, scope: str
) -> None:
    cells = _recipe(
        tmp_path,
        "cells",
        fields='options = {"tracks": ["7", "9"], "fast": [True, False]}\n'
        '    default_options = {"tracks": "7", "fast": True}',
    )
    profile = catalog._client.home / "profiles/default"
    initial = profile.read_text()
    chip = _recipe(
        tmp_path,
        "chip",
        f'"cells/1.0", Package, "{scope}", options={{"tracks": "9", "fast": False}}',
    )
    results = []
    for tracks in ("9", "7"):
        profile.write_text(initial + f"\n[options]\ncells/*:tracks={tracks}\ncells/*:fast=False\n")
        library = catalog.prepare(locked_recipe(catalog, cells)).publish()
        profile.write_text(
            initial if tracks == "9" else initial + "\n[options]\ncells/*:tracks=7\n"
        )
        run = catalog.prepare(locked_recipe(catalog, chip))
        ctx = run.context
        selected = ctx.build_inputs if scope == "build" else ctx.dependencies
        assert selected["cells"].package_id == library.package_id
        assert selected["cells"].options == {"tracks": tracks, "fast": "False"}
        published = run.publish()
        results.append(published)
        assert published.package_id == ctx._graph.package_id(ctx.ref)
        assert catalog.info(published.ref).package_id == published.package_id
        assert bool(catalog.context(published.ref).dependencies) == (scope == "runtime")
    assert results[0].ref == results[1].ref
    assert results[0].package_id != results[1].package_id
    assert results[0].binary_ref
    assert catalog.get(results[0].binary_ref).package_id == results[0].package_id


def test_private_input_does_not_override_same_name_in_another_branch(
    catalog: Catalog, tmp_path: Path
) -> None:
    cells = _recipe(
        tmp_path,
        "cells",
        fields='options = {"tracks": ["7", "9"]}\n    default_options = {"tracks": "7"}\n'
        '    artifacts = {"lib": "cells.lib"}',
    )
    (cells.parent / "cells.lib").write_text("cells")
    profile = catalog._client.home / "profiles/default"
    original = profile.read_text()
    for tracks in ("7", "9"):
        profile.write_text(original + f"\n[options]\ncells/*:tracks={tracks}\n")
        catalog.prepare(locked_recipe(catalog, cells)).publish()
    profile.write_text(original)
    rtl = _recipe(
        tmp_path,
        "rtl",
        '"cells/1.0", Package, "build", options={"tracks": "7"}, pin=True',
        fields='artifacts = {"rtl":"top.sv"}',
    )
    (rtl.parent / "top.sv").write_text("module top; endmodule")
    upstream = catalog.prepare(locked_recipe(catalog, rtl)).publish()
    design = _recipe(
        tmp_path,
        "design",
        '"rtl/1.0", Package, "build"',
        '"cells/1.0", Package, "build", options={"tracks": "9"}',
    )
    ctx = catalog.prepare(locked_recipe(catalog, design)).context
    assert ctx.build_inputs["cells"].options == {"tracks": "9"}
    ctx.materialize(ctx.build_inputs.direct(metadata_only=True))
    assert ctx.build_inputs["cells"].file("lib").read_text() == "cells"
    assert not ctx.built_from(upstream.ref, ctx.build_inputs["cells"])
    design.write_text(
        design.read_text().replace('Package, "build")', 'Package, "build", inherit_pins=True)')
    )
    before = design.with_name("conan.lock").read_bytes()
    with pytest.raises(Conflict, match="cells"):
        create_lockfile(catalog._client, design)
    assert design.with_name("conan.lock").read_bytes() == before


def test_conflicting_input_defaults_and_invalid_options(catalog: Catalog, tmp_path: Path) -> None:
    from vectra.api.errors import CatalogError

    catalog.prepare(locked_recipe(catalog, _recipe(tmp_path, "cells"))).publish()
    declaration = '"cells/1.0", Package, "build", options={"bad": "value"}'
    path = _recipe(tmp_path, "chip", declaration, fields='default_options = {"cells/*:other": "1"}')
    with pytest.raises(CatalogError, match=r"Input\.options or default_options"):
        catalog.read_recipe(path)
    path = _recipe(tmp_path, "chip", declaration)
    with pytest.raises(CatalogError, match="bad"):
        create_lockfile(catalog._client, path)


def test_same_binary_rejects_changed_metadata(catalog: Catalog) -> None:
    ref = Ref("report/1.0")
    first = publish(catalog, FIXTURE_RECIPE, PackageInput(ref, {"size": 1}))
    with pytest.raises(Conflict, match="Different metadata"):
        publish(catalog, FIXTURE_RECIPE, PackageInput(ref, {"size": 2}))
    assert catalog.info(first.ref).payload == {"size": 1}
    assert first.binary_ref
    catalog._client.remote = None
    assert documents(catalog._client, first.binary_ref).result.payload == {"size": 1}


def test_lock_update_checks_metadata_before_replacing_lock(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("cells/1.0")))
    design = _recipe(tmp_path, "design", '"cells/1.0", Package, "runtime"')
    lock = create_lockfile(catalog._client, design)
    original = lock.read_bytes()
    monkeypatch.setattr(
        "conan.api.subapi.download.DownloadAPI.package_metadata", lambda *_args: None
    )
    assert catalog.info(library.ref).package_id == library.package_id
    with pytest.raises(InvalidPackage, match=r"Cannot read Vectra metadata for cells/1\.0"):
        create_lockfile(catalog._client, design, update=True)
    assert lock.read_bytes() == original
    assert catalog.info(library.ref).package_id == library.package_id


def test_declared_options_and_cli_select_the_same_binary(catalog: Catalog, tmp_path: Path) -> None:
    from vectra._internal.conan.commands import command_graph

    cells = _recipe(
        tmp_path,
        "cells",
        fields='options = {"tracks": [7, 9]}\n    default_options = {"tracks": 7}',
    )
    profile = catalog._client.home / "profiles/default"
    initial = profile.read_text()
    for tracks in (7, 9):
        profile.write_text(initial + f"\n[options]\ncells/*:tracks={tracks}\n")
        catalog.prepare(locked_recipe(catalog, cells)).publish()
    profile.write_text(initial)
    chip = _recipe(tmp_path, "chip", '"cells/1.0", Package, "build", options={"tracks": 7}')
    default = catalog.prepare(locked_recipe(catalog, chip)).publish()
    override = command_graph(
        catalog._client.run("graph", "info", str(chip), "-o:h", "cells/*:tracks=9")
    )
    chip = _recipe(tmp_path, "chip", '"cells/1.0", Package, "build", options={"tracks": 9}')
    changed = catalog.prepare(locked_recipe(catalog, chip)).publish()
    assert default.ref != changed.ref
    assert default.package_id != changed.package_id
    assert changed.package_id == override.root.pref.package_id
