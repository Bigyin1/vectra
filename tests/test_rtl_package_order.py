"""PySlang package ordering around preprocessor directives."""

from dataclasses import replace
from pathlib import Path

import pytest

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.config import Ordering, SingleUnitOptions, VectraConfig
from vectra.api.errors import InvalidPackage, SingleUnitCheckError
from vectra.api.records import Ref
from vectra.api.rtl import SourceList, SourceOrderBlock, source_list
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
    assert "unknown module 'cell_model'" in error.value.diagnostics[0]


@pytest.mark.parametrize("ordering", list(Ordering))
@pytest.mark.parametrize("narrow", [False, True])
def test_check_error_carries_unpruned_inputs(
    tmp_path: Path, ordering: Ordering, *, narrow: bool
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
    config = VectraConfig(single_unit=SingleUnitOptions(ordering=ordering, narrow=narrow))
    with pytest.raises(SingleUnitCheckError) as error:
        source_list(catalog, locked_recipe(catalog, path), config=config)
    assert error.value.sources.files == (root / "top.sv", root / "unused.sv")
    assert "missing_cell" in error.value.diagnostics[0]


def test_package_cycles_provide_no_recoverable_list(tmp_path: Path) -> None:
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
    with pytest.raises(InvalidPackage, match="Cycle in single-unit order") as caught:
        source_list(catalog, locked_recipe(catalog, path))
    assert not isinstance(caught.value, SingleUnitCheckError)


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


@pytest.mark.parametrize("narrow", [False, True])
def test_full_order_cannot_hide_a_missing_module_behind_a_package_define(
    tmp_path: Path, *, narrow: bool
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.conditional/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: ['*.sv']}
  fixed: {add: [words.sv, top.sv]}
targets:
  synth: {filesets: [rtl], tops: [top]}
  sim: {filesets: [fixed], tops: [top]}
""",
            "top.sv": """\
module top;
import words::*;
`ifdef FEATURE
localparam int X = 3;
`else
missing_cell u();
`endif
endmodule
""",
            "words.sv": "`define FEATURE\npackage words; typedef int word_t; endpackage\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    config = VectraConfig.model_validate({"single_unit": {"ordering": "full", "narrow": narrow}})
    with pytest.raises(InvalidPackage, match="Ambiguous single-unit order") as caught:
        source_list(catalog, recipe, target="synth", config=config)
    assert not isinstance(caught.value, SingleUnitCheckError)
    assert all(
        term in str(caught.value) for term in ("FEATURE", "top.sv", "words.sv", "explicitly")
    )
    assert source_list(catalog, recipe, target="sim", config=config).files == (
        root / "words.sv",
        root / "top.sv",
    )


@pytest.mark.parametrize(
    ("before", "after", "body"),
    [
        ("`default_nettype none", "`default_nettype wire", "assign implicit_net = 1'b0;"),
        ("`timescale 1ns/1ps", "`timescale 1ps/1ps", "missing_cell u();"),
    ],
)
def test_sorting_cannot_change_directives_even_if_the_baseline_fails(
    tmp_path: Path, before: str, after: str, body: str
) -> None:
    files = write_files(
        tmp_path,
        {
            "pre.sv": before + "\n",
            "top.sv": f"module top; import words::*; {body} endmodule\n",
            "words.sv": after + "\npackage words; typedef int word_t; endpackage\n",
        },
    )
    inputs = SourceList(tuple(files.values()), "synth", tops=("top",), single_unit=True)
    with pytest.raises(InvalidPackage, match=r"compiler directive in .*words\.sv"):
        order_single_unit(inputs, packages_only=True)


@pytest.mark.parametrize("ordering", list(Ordering))
def test_no_top_preserves_soft_ip_and_library_lookup_is_lazy(
    tmp_path: Path, ordering: Ordering
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.library/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: ['*.sv'], vlibs: [library]}
targets:
  default: {filesets: [rtl]}
  synth: {filesets: [rtl], tops: [top]}
""",
            "top.sv": "module top; used_cell u(); endmodule\n",
            "unused.sv": "module unused; endmodule\n",
            "library/top.sv": "module top; missing u(); endmodule\n",
            "library/used_cell.v": "module used_cell; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    config = VectraConfig(single_unit=SingleUnitOptions(ordering=ordering, narrow=True))
    library = source_list(catalog, recipe, config=config)
    assert not library.tops
    assert library.files == (root / "top.sv", root / "unused.sv")
    selected = source_list(catalog, recipe, target="synth", config=config)
    assert selected.files == (root / "top.sv",)
    assert selected.vlibs == (root / "library",)


@pytest.mark.parametrize("packages_only", [True, False])
def test_moving_a_time_literal_across_timescales_requires_manual_order(
    tmp_path: Path, *, packages_only: bool
) -> None:
    paths = write_files(
        tmp_path,
        {
            "pre.sv": "`timescale 1ns/1ps\n",
            "top.sv": "`timescale 1ps/1ps\n"
            "module top; import words::*; localparam time actual = DELAY; endmodule\n",
            "words.sv": "package words; localparam time DELAY = 1ns; endpackage\n",
        },
    )
    files = tuple(paths.values())
    inputs = SourceList(
        files, "synth", tops=("top",), single_unit=True, _order=(SourceOrderBlock(files, ()),)
    )
    # Both orders compile, but DELAY would silently change from 1000 to 1.
    with pytest.raises(InvalidPackage, match=r"compiler directive in .*top\.sv") as caught:
        order_single_unit(inputs, packages_only=packages_only)
    assert not isinstance(caught.value, SingleUnitCheckError)
    assert "words.sv" in str(caught.value)
    manual = replace(inputs, files=(files[0], files[2], files[1]), _order=())
    assert order_single_unit(manual, packages_only=packages_only).files == manual.files


@pytest.mark.parametrize("packages_only", [True, False])
@pytest.mark.parametrize("directive", ["`default_nettype none", "`celldefine", "`resetall"])
def test_directive_in_a_textual_include_pins_the_file_loading_it(
    tmp_path: Path, directive: str, *, packages_only: bool
) -> None:
    write_files(tmp_path, {"state.svh": directive + "\n"})
    paths = write_files(
        tmp_path,
        {
            "top.sv": "module top; import words::*; endmodule\n",
            "config.sv": '`include "state.svh"\n',
            "words.sv": "package words; typedef int word_t; endpackage\n",
        },
    )
    files = tuple(paths.values())
    inputs = SourceList(
        files,
        "synth",
        tops=("top",),
        single_unit=True,
        incdirs=(tmp_path,),
        _order=(SourceOrderBlock(files, ()),),
    )
    with pytest.raises(InvalidPackage, match=r"compiler directive in .*config\.sv"):
        order_single_unit(inputs, packages_only=packages_only)


@pytest.mark.parametrize("packages_only", [True, False])
def test_directive_before_the_region_does_not_prevent_local_sorting(
    tmp_path: Path, *, packages_only: bool
) -> None:
    paths = write_files(
        tmp_path,
        {
            "pre.sv": "`default_nettype none\n",
            "top.sv": "// `timescale 1ps/1ps\n`ifdef OFF\n`celldefine\n`endif\n"
            "module top; import words::*; endmodule\n",
            "words.sv": "package words; typedef int word_t; endpackage\n",
        },
    )
    files = tuple(paths.values())
    inputs = SourceList(
        files, "synth", tops=("top",), single_unit=True, _order=(SourceOrderBlock(files, ()),)
    )
    result = order_single_unit(inputs, packages_only=packages_only)
    assert result.files == (files[0], files[2], files[1])


@pytest.mark.parametrize(
    "declaration",
    [
        "parameter type T = `WORD_TYPE;",
        "localparam logic [`WIDTH-1:0] MASK = '1;",
    ],
)
def test_order_repairs_a_package_parameter_with_a_late_macro(
    tmp_path: Path, declaration: str
) -> None:
    paths = write_files(
        tmp_path,
        {
            "words.sv": f"package words; {declaration} endpackage\n",
            "top.sv": "module top; import words::*; endmodule\n",
            "config.svh": "`define WORD_TYPE int\n`define WIDTH 4\n",
        },
    )
    files = tuple(paths.values())
    inputs = SourceList(
        files, "synth", tops=("top",), single_unit=True, _order=(SourceOrderBlock(files, ()),)
    )
    ordered = order_single_unit(inputs)
    assert ordered.files == (paths["config.svh"], paths["words.sv"], paths["top.sv"])


def test_package_sort_respects_directives_inside_a_module(tmp_path: Path) -> None:
    paths = write_files(
        tmp_path,
        {
            "top.sv": "module top; import words::*;\n`pragma diagnostic push\nendmodule\n",
            "words.sv": "package words; typedef int word_t; endpackage\n",
        },
    )
    inputs = SourceList(tuple(paths.values()), "synth", tops=("top",), single_unit=True)
    with pytest.raises(InvalidPackage, match=r"compiler directive in .*top\.sv"):
        order_single_unit(inputs, packages_only=True)
