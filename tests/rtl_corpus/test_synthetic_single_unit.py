"""Elaborate the local single-unit corpus with PySlang and Verilator."""

from __future__ import annotations

from pathlib import Path
from shutil import which
from subprocess import run

import pytest

from tests.helpers import locked_recipe
from tests.rtl_corpus.projects import materialize, resolve
from vectra.api.catalog import Catalog
from vectra.api.config import VectraConfig
from vectra.api.rtl import SourceList, source_list
from vectra.api.single_unit import narrow_single_unit, order_single_unit, validate_single_unit
from vectra.testing.configuration import configured_home

pytestmark = pytest.mark.rtl_corpus


def _lint(inputs: SourceList, cwd: Path) -> None:
    executable = which("verilator-cli") or which("verilator")
    assert executable is not None, "Install Verilator to run the RTL corpus tests"
    result = run(  # noqa: S603 - Execute the installed Verilator with local corpus inputs.
        [
            executable,
            "--lint-only",
            "--top-module",
            inputs.tops[0],
            *(f"-I{path}" for path in inputs.incdirs),
            *(f"-D{define}" for define in inputs.defines),
            *map(str, inputs.files),
        ],
        cwd=cwd,
        check=False,
        text=True,
        capture_output=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("target", ["capture", "calibrated"])
@pytest.mark.parametrize("discover_packages", [False, True], ids=("listed", "discovered"))
def test_acquisition_pipeline_single_unit(
    tmp_path: Path, target: str, *, discover_packages: bool
) -> None:
    root = tmp_path / "acquisition"
    selected = f"{target}_auto" if discover_packages else target
    inputs = resolve(tmp_path, "acquisition", selected)

    assert len(inputs.files) > 250
    assert (root / "rtl/include/noise_config.svh" in inputs.files) is discover_packages
    assert validate_single_unit(inputs).diagnostics

    ordered = order_single_unit(inputs)
    narrowed = narrow_single_unit(ordered)
    names = tuple(path.name for path in narrowed.files)
    assert len(ordered.files) - len(narrowed.files) == 144
    assert names.index("width_alias.svh") < names.index("unit_constants.sv")
    assert names.index("sample_config.svh") < names.index("acquisition_top.sv")
    package_name = "measurement_pkg.svh" if discover_packages else "measurement_pkg.sv"
    assert names.index(package_name) < names.index("acquisition_top.sv")
    if discover_packages:
        assert names.index("acquisition_scale_pkg.svh") < names.index(package_name)
        assert root / "rtl/include" in narrowed.incdirs
    assert {"measurement_constants.svh", "noise_config.svh"}.isdisjoint(names)
    assert {"capture_ff.sv", "sample_valid.v"}.issubset(names)
    assert all(not name.startswith("unused_") for name in names)
    assert ("calibration.sv" in names) == (target == "calibrated")
    assert not validate_single_unit(narrowed).diagnostics
    _lint(narrowed, root)


def test_order_nearly_separable_packet_router(tmp_path: Path) -> None:
    root = tmp_path / "packet-router"
    path = materialize("packet-router", root)
    config = VectraConfig.load(root / ".vectra.yaml")
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    raw = source_list(catalog, recipe, target="synth", single_unit=True)
    assert len(raw.files) == 203
    assert raw.files[0].name == "a_packet_router.sv"
    assert validate_single_unit(raw).diagnostics

    ordered = source_list(catalog, recipe, target="synth", config=config)

    assert ordered.single_unit
    assert set(ordered.files) - set(raw.files) == {root / "rtl/config/reset.svh"}
    assert set(raw.files).issubset(ordered.files)
    assert tuple(path.name for path in ordered.package_files) == (
        "z_packet_pkg.sv",
        "y_queue_policy_pkg.sv",
    )
    names = tuple(path.name for path in ordered.files)
    assert names.index("reset.svh") < names.index("a_packet_router.sv")
    assert names.index("y_queue_policy_pkg.sv") < names.index("queue_0_0.sv")
    assert order_single_unit(ordered) == ordered
    assert not validate_single_unit(ordered).diagnostics
    _lint(ordered, root)
