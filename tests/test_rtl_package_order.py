"""PySlang package ordering around preprocessor directives."""

from dataclasses import replace
from pathlib import Path

import pytest

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.config import CheckErrorPolicy, ExperimentalOptions, SingleUnitMode, VectraConfig
from vectra.api.errors import InvalidPackage, SingleUnitCheckError
from vectra.api.records import Ref
from vectra.api.rtl import SourceList, source_list
from vectra.api.single_unit import order_single_unit
from vectra.testing.configuration import configured_home


def _conditional_cycle(tmp_path: Path) -> tuple[Path, ...]:
    declarations = {
        "top.sv": "module top; import second::*; endmodule\n",
        "second.sv": "package second; import first::*; endpackage\n",
        "first.sv": """\
package first;
`ifdef USE_SECOND
  import second::*;
`endif
endpackage
""",
    }
    write_files(tmp_path, declarations)
    return tuple(tmp_path / name for name in declarations)


def test_single_unit_package_sort_follows_only_the_active_branch(tmp_path: Path) -> None:
    pytest.importorskip("pyslang")
    files = _conditional_cycle(tmp_path)
    inputs = SourceList(files, "synth", tops=("top",), single_unit=True)
    assert order_single_unit(inputs, packages_only=True).files == files[::-1]

    enabled = replace(inputs, defines=("USE_SECOND",))
    with pytest.raises(InvalidPackage, match="Cycle in single-unit order"):
        order_single_unit(enabled, packages_only=True)


_WARN = VectraConfig.model_validate({"experimental": {"on_check_error": "warn"}})


def test_default_checks_sorted_list_and_distinguishes_omissions(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.consumer/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [top.sv, words.svh]}
  models: {add: [models]}
  filtered: {add: [top.sv, words.svh, models], exclude: [models]}
targets:
  synth: {filesets: [rtl], tops: [top]}
  sim: {filesets: [rtl, models], tops: [top]}
  filtered: {filesets: [filtered], tops: [top]}
""",
            "top.sv": "module top; import words::*; word_t value; cell_model m(); endmodule\n",
            "words.svh": "package words; typedef int word_t; endpackage\n",
            "models/gate.sv": "module cell_model; endmodule\n",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    expected = (root / "words.svh", root / "top.sv")
    assert source_list(catalog, recipe, target="synth").files == expected
    assert source_list(catalog, recipe, target="sim").files == (*expected, root / "models/gate.sv")
    assert not caplog.messages

    with pytest.raises(SingleUnitCheckError, match="unknown module 'cell_model'") as error:
        source_list(catalog, recipe, target="filtered")
    assert error.value.sources.files == expected
    continued = source_list(catalog, recipe, target="filtered", config=_WARN)
    assert continued == error.value.sources
    assert "unknown module 'cell_model'" in caplog.text
    assert "Continuing" in caplog.text


@pytest.mark.parametrize(
    "mode", [SingleUnitMode.CHECK, SingleUnitMode.NARROW, SingleUnitMode.ORDER]
)
def test_warn_returns_unpruned_inputs_after_a_failed_check(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, mode: SingleUnitMode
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
            "top.sv": "module top; missing_cell inst(); endmodule\n",
            "unused.sv": "module unused; endmodule\n",
        },
    )
    config = VectraConfig(
        experimental=ExperimentalOptions(single_unit=mode, on_check_error=CheckErrorPolicy.WARN)
    )
    inputs = source_list(catalog, locked_recipe(catalog, path), config=config)
    assert inputs.files == (root / "top.sv", root / "unused.sv")
    assert "missing_cell" in caplog.text


def test_allowing_check_errors_does_not_hide_package_cycles(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.cycle/1.0"))
    _conditional_cycle(root)
    write_files(
        root,
        {
            "sources.yaml": """\
filesets: {rtl: {add: [.]}}
targets: {default: {filesets: [rtl], defines: [USE_SECOND], tops: [top]}}
"""
        },
    )
    with pytest.raises(InvalidPackage, match="Cycle in single-unit order"):
        source_list(catalog, locked_recipe(catalog, path), config=_WARN)


def test_package_sort_rejects_a_changed_preprocessor_branch(tmp_path: Path) -> None:
    files = write_files(
        tmp_path,
        {
            "top.sv": "module top; import words::*; word_t value; endmodule\n",
            "width.svh": "`define WIDE\n",
            "words.sv": """\
package words;
`ifdef WIDE
    typedef int word_t;
`else
    typedef byte word_t;
`endif
endpackage
""",
        },
    )
    inputs = SourceList(tuple(files.values()), "synth", tops=("top",), single_unit=True)
    with pytest.raises(InvalidPackage, match="changes active syntax"):
        order_single_unit(inputs, packages_only=True)
