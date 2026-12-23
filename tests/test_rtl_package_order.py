"""Optional Slang validation of generated source lists."""

from pathlib import Path

import pytest

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra._internal.config import VectraConfig
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
from vectra._internal.rtl.inputs import SourceList, sort_packages, source_list
from vectra._internal.rtl.slang import run_slang
from vectra.testing.configuration import configured_home


@pytest.mark.parametrize(("enabled", "single_unit"), [(True, False), (False, True)])
def test_missing_module_preserves_all_selected_inputs(
    tmp_path: Path, enabled: bool, single_unit: bool, capfd: pytest.CaptureFixture[str]
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.unresolved/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets: {rtl: {add: [.]}}
targets: {default: {filesets: [rtl], tops: [top]}}
""",
            "top.sv": "module top; import words::*; missing_cell inst(); endmodule\n",
            "unused.sv": "module unused; endmodule\n",
            "words.sv": "package words; endpackage\n",
        },
    )
    config = VectraConfig(single_unit=single_unit, sort_packages=enabled)
    inputs = source_list(catalog, locked_recipe(catalog, path), config=config)
    assert inputs.single_unit is single_unit
    expected = ["top.sv", "unused.sv", "words.sv"]
    if enabled:
        expected.insert(0, expected.pop())
    assert [path.name for path in inputs.files] == expected
    assert not run_slang(inputs)
    assert "unknown module 'missing_cell'" in capfd.readouterr().err


def test_only_driver_diagnostics_are_printed(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    files = write_files(
        tmp_path,
        {
            "top.sv": (
                "module top; import words::*; logic [3:0] a; logic [7:0] b; "
                "assign a=b; int x=bad; endmodule\n"
            ),
            "words.sv": "package words; endpackage\n",
        },
    )
    inputs = SourceList(tuple(files.values()), "sim", tops=("top",))
    assert not run_slang(inputs, args=["-Wwidth-trunc"])
    errors = capfd.readouterr().err
    assert "undeclared identifier 'bad'" in errors
    assert "truncates" in errors
    assert "before its declaration" not in errors


def test_generated_package_inventory_with_manual_and_automatic_order(tmp_path: Path) -> None:
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {prelude: {add: [defs.svh]}, rtl: {add: [lib, top.sv]}}\n"
            "targets: {default: {filesets: [prelude, rtl], tops: [top]}}\n",
            "defs.svh": "`define WIDTH 4\n",
            "lib/words.sv": "package words; typedef logic [`WIDTH-1:0] word_t; endpackage\n",
            "lib/spare.sv": "module spare; endmodule\n",
            "top.sv": "module top; import words::*; word_t value; endmodule\n",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    manual = source_list(catalog, recipe, config=VectraConfig(sort_packages=False))
    inputs = source_list(catalog, recipe)
    assert inputs.files == sort_packages(manual).files
    assert inputs.files[:2] == (root / "defs.svh", root / "lib/words.sv")
    assert inputs.package_files == (root / "lib/words.sv",)
    assert run_slang(inputs)


@pytest.mark.parametrize("compat_vcs", [False, True])
def test_driver_errors_survive_disabled_warnings(
    tmp_path: Path, compat_vcs: bool, capfd: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "top.sv"
    path.write_text("module top; initial $nosuchfunction; endmodule\n")
    inputs = SourceList((path,), "sim", tops=("top",))
    flags = ["--compat", "vcs"] if compat_vcs else []
    assert not run_slang(inputs, args=[*flags, "-Wnone"])
    assert "error: unknown system name" in capfd.readouterr().err
