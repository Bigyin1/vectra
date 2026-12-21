"""Conan constraints shared across otherwise private transformations."""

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
        path = _recipe(tmp_path, name, f'"{previous}/1.0", Package, "build"')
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
        assert trace.recipe_downloads == 2
        assert trace.package_downloads == 0
    pnr = _recipe(
        tmp_path, "soc-pnr", '"synth/1.0", Package, "build"', '"cpu-pnr/3.0", Package, "build"'
    )
    with pytest.raises(Conflict, match="cpu-pnr"):
        create_lockfile(reader._client, pnr)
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


def test_different_private_rtl_versions_can_coexist(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    tech = env.publish(env.package(Ref("techlib/1.0")))
    for name, version in (("cpu", "1.0"), ("gpu", "2.0")):
        env.publish(env.package(Ref(f"utils/{version}")))
        rtl = _recipe(
            tmp_path,
            name,
            f'"utils/{version}", Package, "runtime"',
            '"techlib/1.0", Package, "runtime", propagate=True',
        )
        env.catalog.prepare(locked_recipe(env.catalog, rtl)).publish()
        path = _recipe(tmp_path, f"{name}-pnr", f'"{name}/1.0", Package, "build"')
        env.catalog.prepare(locked_recipe(env.catalog, path)).publish()
    path = _recipe(
        tmp_path, "soc", '"cpu-pnr/1.0", Package, "build"', '"gpu-pnr/1.0", Package, "build"'
    )
    recipe = locked_recipe(env.catalog, path)
    lock = recipe.lockfile.read_text()
    assert str(tech.ref) in lock and "utils/" not in lock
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
        '"cells/1.0", Package, "build", propagate=True',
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


def test_export_preserves_options_selected_by_a_private_input(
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
    layout = _recipe(tmp_path, "route", '"design/1.0", Package, "build"')
    catalog.prepare(locked_recipe(catalog, layout)).publish()
    chip = _recipe(
        tmp_path,
        "chip",
        '"route/1.0", Package, "build"',
        fields='default_options = {"cells/*:tracks": "9"}',
    )
    assert "route" in catalog.prepare(locked_recipe(catalog, chip)).context.build_inputs
