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
from vectra.api.single_unit import sort_packages, validate_single_unit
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
    assert sort_packages(inputs).files == files[::-1]

    enabled = replace(inputs, defines=("USE_SECOND",))
    with pytest.raises(InvalidPackage, match="Cycle in single-unit order"):
        sort_packages(enabled)


def test_explicit_validation_of_sorted_list_distinguishes_omissions(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.consumer/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: ['*.sv*']}
  models: {add: [models]}
  filtered: {add: ['*.sv*', models], exclude: [models]}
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

    filtered = source_list(catalog, recipe, target="filtered")
    assert filtered.files == expected
    assert "unknown module 'cell_model'" in validate_single_unit(filtered).diagnostics[0]
    assert not validate_single_unit(source_list(catalog, recipe, target="synth")).diagnostics


@pytest.mark.parametrize("ordering", list(Ordering))
@pytest.mark.parametrize("narrow", [False, True])
def test_narrow_accepts_identical_errors_after_sorting(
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
            "top.sv": "module top; import words::*; missing_cell inst(); endmodule\n",
            "unused.sv": "module unused; endmodule\n",
            "words.sv": "package words; endpackage\n",
        },
    )
    config = VectraConfig(single_unit=SingleUnitOptions(ordering=ordering, narrow=narrow))
    inputs = source_list(catalog, locked_recipe(catalog, path), config=config)
    expected = ["top.sv", "words.sv"] if narrow else ["top.sv", "unused.sv", "words.sv"]
    if ordering is Ordering.PACKAGES:
        expected.insert(0, expected.pop())
    assert [path.name for path in inputs.files] == expected
    assert "missing_cell" in validate_single_unit(inputs).diagnostics[0]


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


def test_package_sort_warns_on_a_changed_preprocessor_branch(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    files = write_files(
        tmp_path,
        {
            "top.sv": "module top; import words::*; word_t value; endmodule\n",
            "width.sv": "`define WIDE\n",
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
    assert sort_packages(inputs).files[0] == files["words.sv"]
    assert "changes active syntax" in caplog.text


@pytest.mark.parametrize("narrow", [False, True])
def test_package_sort_warns_if_a_define_hides_a_missing_module(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, *, narrow: bool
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
    config = VectraConfig.model_validate({"single_unit": {"narrow": narrow}})
    result = source_list(catalog, recipe, target="synth", config=config)
    assert result.files == (root / "words.sv", root / "top.sv")
    assert all(term in caplog.text for term in ("changes active syntax", "top.sv", "explicitly"))
    caplog.clear()
    assert source_list(catalog, recipe, target="sim", config=config).files == (
        root / "words.sv",
        root / "top.sv",
    )
    assert not caplog.messages


@pytest.mark.parametrize(
    ("before", "after", "body"),
    [
        ("`default_nettype none", "`default_nettype wire", "assign implicit_net = 1'b0;"),
        ("`timescale 1ns/1ps", "`timescale 1ps/1ps", "missing_cell u();"),
    ],
)
def test_sorting_warns_on_setting_changes_even_if_the_baseline_fails(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, *, before: str, after: str, body: str
) -> None:
    files = write_files(
        tmp_path,
        {
            "pre.sv": before + "\n",
            "top.sv": f"module top; import words::*; {body} endmodule\n",
            "words.sv": "package words; typedef int word_t; endpackage\n" + after + "\n",
        },
    )
    inputs = SourceList(tuple(files.values()), "synth", tops=("top",), single_unit=True)
    assert sort_packages(inputs).files[0].name == "words.sv"
    assert "changed compiler settings for package words" in caplog.text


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


def test_moving_a_time_literal_across_timescales_warns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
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
        files,
        "synth",
        tops=("top",),
        single_unit=True,
        _order=(SourceOrderBlock(files[:1]), SourceOrderBlock(files[1:])),
    )
    # Both orders compile, but the effective DELAY changes from 1000 to 1.
    manual = replace(inputs, files=(files[0], files[2], files[1]))
    assert sort_packages(inputs).files == manual.files
    assert "changed compiler settings for package words" in caplog.text
    caplog.clear()
    assert sort_packages(manual).files == manual.files
    assert not caplog.messages


def test_included_directive_changes_package_settings(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    write_files(tmp_path, {"state.svh": "`default_nettype none\n"})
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
        _order=(SourceOrderBlock(files),),
    )
    assert sort_packages(inputs).files[0].name == "words.sv"
    assert "changed compiler settings for package words" in caplog.text


def test_directive_before_the_region_does_not_prevent_local_sorting(tmp_path: Path) -> None:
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
        files,
        "synth",
        tops=("top",),
        single_unit=True,
        _order=(SourceOrderBlock(files[:1]), SourceOrderBlock(files[1:])),
    )
    result = sort_packages(inputs)
    assert result.files == (files[0], files[2], files[1])


@pytest.mark.parametrize(
    "declaration",
    [
        "parameter type T = `WORD_TYPE;",
        "localparam logic [`WIDTH-1:0] MASK = '1;",
    ],
)
def test_sort_keeps_late_macros_in_place(tmp_path: Path, declaration: str) -> None:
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
        files, "synth", tops=("top",), single_unit=True, _order=(SourceOrderBlock(files),)
    )
    ordered = sort_packages(inputs)
    assert ordered.files == inputs.files
    assert validate_single_unit(ordered).diagnostics


def test_unrelated_pragma_does_not_block_package_sorting(tmp_path: Path) -> None:
    paths = write_files(
        tmp_path,
        {
            "top.sv": "module top; import words::*;\n`pragma diagnostic push\nendmodule\n",
            "words.sv": "package words; typedef int word_t; endpackage\n",
        },
    )
    inputs = SourceList(tuple(paths.values()), "synth", tops=("top",), single_unit=True)
    assert sort_packages(inputs).files == inputs.files[::-1]


def test_package_dependencies_ignore_modules_in_the_same_file(tmp_path: Path) -> None:
    paths = write_files(
        tmp_path,
        {
            "top.sv": "module top; endmodule\n",
            "first.sv": "package first; endpackage\nmodule helper; import second::*; endmodule\n",
            "second.sv": "package second; import first::*; endpackage\n",
            "unused.sv": "package unused; endpackage\n",
        },
    )
    inputs = SourceList(tuple(paths.values()), "synth", tops=("top",))
    ordered = sort_packages(inputs)
    assert [path.name for path in ordered.files] == ["first.sv", "second.sv", "unused.sv", "top.sv"]
    assert sort_packages(ordered) == ordered


def test_order_uses_active_declarations_and_their_include_owners(tmp_path: Path) -> None:
    write_files(tmp_path, {"types.svh": "package types; typedef int t; endpackage\n"})
    paths = write_files(
        tmp_path,
        {
            "top.sv": "module top; endmodule\n",
            "optional.sv": "`ifdef EXTRA\npackage extra; endpackage\n`endif\n",
            "consumer.sv": "package consumer; typedef types::t value_t; endpackage\n",
            "provider.sv": '`include "types.svh"\n',
        },
    )
    top, optional, consumer, provider = paths.values()
    inputs = SourceList(tuple(paths.values()), "synth", incdirs=(tmp_path,), tops=("top",))
    ordered = sort_packages(inputs)
    assert ordered.files == (provider, consumer, top, optional)
    assert ordered.package_files == (provider, consumer)
    enabled = sort_packages(replace(inputs, defines=("EXTRA",)))
    assert enabled.files == (optional, provider, consumer, top)
    assert enabled.package_files == (optional, provider, consumer)


def test_package_inventory_tracks_the_active_branch_after_a_move(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    paths = write_files(
        tmp_path,
        {
            "config.sv": "`define ENABLED\n",
            "top.sv": "module top; endmodule\n",
            "words.sv": "`ifdef ENABLED\npackage words; endpackage\n`endif\n",
        },
    )
    ordered = sort_packages(SourceList(tuple(paths.values()), "synth", tops=("top",)))
    assert ordered.files[0] == paths["words.sv"]
    assert not ordered.package_files
    assert "changes active syntax" in caplog.text


def test_generation_warns_about_imports_across_fixed_groups_only(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    paths = write_files(
        tmp_path,
        {
            "top.sv": "module top; import words::*; missing_cell u(); endmodule\n",
            "words.sv": "package words; endpackage\n",
            "other.sv": "module other; endmodule\n",
        },
    )
    files = tuple(paths.values())
    inputs = SourceList(
        files,
        "synth",
        tops=("top",),
        _order=(
            SourceOrderBlock(files[:1]),
            SourceOrderBlock(files[1:]),
        ),
    )
    assert sort_packages(inputs).files == files
    assert "import of package 'words' before its declaration" in caplog.text
    assert "missing_cell" not in caplog.text
