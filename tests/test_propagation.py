"""Pin choices along one transformation chain and isolate independent chains."""

from pathlib import Path

import pytest

from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.conan.lockfile import create_lockfile
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.records import Ref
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


def _publish_stages(catalog: Catalog, tmp_path: Path, cpu: Ref) -> None:
    rtl = _recipe(
        tmp_path,
        "soc-rtl",
        '"helper/1.0", Package, "runtime"',
        '"cpu-pnr/2.0", Package, "dev", propagate=True',
    )
    recipe = locked_recipe(catalog, rtl)
    assert str(cpu) in recipe.lockfile.read_text()
    run = catalog.prepare(recipe)
    assert not run.context.dev_inputs
    assert tuple(run.context.dependencies) == ("helper",)
    assert catalog.prepare(recipe, dev=True).context.dev_inputs["cpu-pnr"].ref == cpu
    run.publish()
    for name, previous in [("dft", "soc-rtl"), ("synth", "dft")]:
        path = _recipe(tmp_path, name, f'"{previous}/1.0", Package, "upstream"')
        catalog.prepare(locked_recipe(catalog, path)).publish()


def test_pnr_pin_survives_private_stages_without_exposing_files(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    cpu = env.publish(env.package(Ref("cpu-pnr/2.0"), files={"cpu.gds": "layout"}))
    env.publish(env.package(Ref("cpu-pnr/3.0")))
    helper = env.publish(env.package(Ref("helper/1.0")))
    _publish_stages(env.catalog, tmp_path, cpu.ref)
    reader = env.new_catalog()
    with trace_operations() as trace:
        context = reader.context(Ref("synth/1.0"))
        assert not context.dependencies and not context.build_inputs and not context.dev_inputs
        assert trace.recipe_downloads == 1
        assert trace.package_downloads == 0
    pnr = _recipe(
        tmp_path, "soc-pnr", '"synth/1.0", Package, "upstream"', '"cpu-pnr/3.0", Package, "build"'
    )
    with pytest.raises(Conflict, match=r"synth/1.0.*cpu-pnr/2.0.*soc-pnr/1.0.*cpu-pnr/3.0"):
        create_lockfile(reader._client, pnr)
    assert not pnr.with_name("conan.lock").exists()
    pnr.write_text(pnr.read_text().replace("cpu-pnr/3.0", "cpu-pnr/2.0"))
    create_lockfile(reader._client, pnr)
    lock = pnr.with_name("conan.lock").read_text()
    assert str(cpu.ref) in lock and str(helper.ref) not in lock
    assert "soc-rtl/" not in lock and "dft/" not in lock
    build = reader.prepare(reader.read_recipe(pnr)).context.build_inputs
    assert [item.ref.package_name for item in build.direct(metadata_only=True)] == [
        "synth",
        "cpu-pnr",
    ]
    assert build["cpu-pnr"].file("cpu.gds").read_text() == "layout"
    assert {item.ref.package_name for item in build.topological()} == {"synth", "cpu-pnr"}


def test_shared_rtl_conflicts_but_independent_layouts_can_coexist(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    for name, version in (("cpu", "1.0"), ("gpu", "2.0")):
        for resource in ("techlib", "sram", "fpu-pnr"):
            env.publish(env.package(Ref(f"{resource}/{version}")))
        rtl = _recipe(
            tmp_path,
            name,
            f'"techlib/{version}", Package, "runtime", propagate=True',
            f'"sram/{version}", Package, "runtime", propagate=True',
            f'"fpu-pnr/{version}", Package, "dev", propagate=True',
        )
        env.catalog.prepare(locked_recipe(env.catalog, rtl)).publish()
        path = _recipe(tmp_path, f"{name}-pnr", f'"{name}/1.0", Package, "upstream"')
        env.catalog.prepare(locked_recipe(env.catalog, path)).publish()
    sim = _recipe(tmp_path, "sim", '"cpu/1.0", Package, "runtime"', '"gpu/1.0", Package, "runtime"')
    with pytest.raises(Conflict, match=r"techlib|sram"):
        create_lockfile(env.catalog._client, sim)
    path = _recipe(
        tmp_path, "soc", '"cpu-pnr/1.0", Package, "build"', '"gpu-pnr/1.0", Package, "build"'
    )
    recipe = locked_recipe(env.catalog, path)
    lock = recipe.lockfile.read_text()
    assert all(name not in lock for name in ("techlib/", "sram/", "fpu-pnr/"))
    ctx = env.catalog.prepare(recipe).context
    assert {item.ref.package_name for item in ctx.build_inputs.topological()} == {
        "cpu-pnr",
        "gpu-pnr",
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
        '"cells/1.0", Package, "runtime", propagate=True',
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
        "design",
        '"cells/1.0", Package, "runtime", propagate=True',
        fields='default_options = {"cells/*:tracks": "9"}',
    )
    catalog.prepare(locked_recipe(catalog, source)).publish()
    layout = _recipe(tmp_path, "route", '"design/1.0", Package, "upstream"')
    catalog.prepare(locked_recipe(catalog, layout)).publish()
    chip = _recipe(
        tmp_path,
        "chip",
        '"route/1.0", Package, "build"',
        fields='default_options = {"cells/*:tracks": "9"}',
    )
    assert "route" in catalog.prepare(locked_recipe(catalog, chip)).context.build_inputs
    consumer = _recipe(
        tmp_path, "consumer", '"route/1.0", Package, "upstream"', '"cells/1.0", Package, "build"'
    )
    with pytest.raises(Conflict, match=r"route/1.0.*cells/1.0#.*consumer/1.0.*cells/1.0#"):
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


def test_two_upstreams_disagree_on_recipe_revision(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    for name in ("synth", "scan"):
        package = env.package(Ref("memory/1.0"))
        package.payload = {"variant": name}
        revision = env.publish(package).ref
        path = _recipe(tmp_path, name, f'"{revision}", Package, "build", propagate=True')
        env.catalog.prepare(locked_recipe(env.catalog, path)).publish()
    route = _recipe(
        tmp_path, "route", '"synth/1.0", Package, "upstream"', '"scan/1.0", Package, "upstream"'
    )
    with pytest.raises(Conflict, match=r"synth/1.0.*memory/1.0#.*scan/1.0.*memory/1.0#"):
        create_lockfile(env.catalog._client, route)


@pytest.mark.parametrize("scope", ["runtime", "build", "dev"])
def test_other_inputs_do_not_inherit_their_internal_pins(
    conan_server: LocalServer, tmp_path: Path, scope: str
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    for version in ("1.0", "2.0"):
        env.publish(env.package(Ref(f"fpu-pnr/{version}")))
    cpu = _recipe(tmp_path, "cpu", '"fpu-pnr/1.0", Package, "dev", propagate=True')
    env.catalog.prepare(locked_recipe(env.catalog, cpu)).publish()
    soc = _recipe(
        tmp_path,
        "soc",
        f'"cpu/1.0", Package, "{scope}", propagate=True',
        '"fpu-pnr/2.0", Package, "dev", propagate=True',
    )
    env.catalog.prepare(locked_recipe(env.catalog, soc)).publish()
    path = _recipe(
        tmp_path, "pnr", '"soc/1.0", Package, "upstream"', '"fpu-pnr/2.0", Package, "build"'
    )
    lock = create_lockfile(env.catalog._client, path)
    assert "fpu-pnr/1.0" not in lock.read_text()
    assert "fpu-pnr/2.0" in lock.read_text()
