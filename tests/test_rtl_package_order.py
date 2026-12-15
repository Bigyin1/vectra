"""PySlang package ordering around preprocessor directives."""

from dataclasses import replace
from pathlib import Path

import pytest

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra._internal.rtl.model import SourceLayout, SourceOrderBlock
from vectra.api.catalog import Catalog
from vectra.api.config import RtlOptions, SlangOptions, VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.rtl import SourceList, source_list
from vectra.api.slang import run_slang, sort_packages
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


def test_package_sort_skips_full_design_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("pyslang")
    files = _conditional_cycle(tmp_path)
    inputs = SourceList(files, "synth", tops=("top",))

    def unexpected_check(*_args: object) -> None:
        pytest.fail("Only an explicit Slang check should request all diagnostics")

    monkeypatch.setattr("pyslang.ast.Compilation.getAllDiagnostics", unexpected_check)
    assert sort_packages(inputs).files == files[::-1]


def test_single_unit_package_sort_follows_only_the_active_branch(tmp_path: Path) -> None:
    pytest.importorskip("pyslang")
    files = _conditional_cycle(tmp_path)
    inputs = SourceList(files, "synth", tops=("top",))
    assert sort_packages(inputs).files == files[::-1]

    enabled = replace(inputs, defines=("USE_SECOND",))
    with pytest.raises(InvalidPackage, match="Cycle in package order"):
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
    assert "unknown module 'cell_model'" in run_slang(filtered).diagnostics[0]
    assert not run_slang(source_list(catalog, recipe, target="synth")).diagnostics


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("single_unit", [False, True])
def test_missing_module_preserves_all_selected_inputs(
    tmp_path: Path, enabled: bool, single_unit: bool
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
    config = VectraConfig(rtl=RtlOptions(single_unit=single_unit, sort_packages=enabled))
    inputs = source_list(catalog, locked_recipe(catalog, path), config=config)
    assert inputs.single_unit is single_unit
    expected = ["top.sv", "unused.sv", "words.sv"]
    if enabled:
        expected.insert(0, expected.pop())
    assert [path.name for path in inputs.files] == expected
    report = run_slang(inputs)
    assert any("missing_cell" in item for item in report.order_errors)
    assert any("before its declaration" in item for item in report.order_errors) is (not enabled)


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
    with pytest.raises(InvalidPackage, match="Cycle in package order"):
        source_list(catalog, locked_recipe(catalog, path))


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
    inputs = SourceList(tuple(files.values()), "synth", tops=("top",))
    assert sort_packages(inputs).files[0] == files["words.sv"]
    assert "changes active syntax" in caplog.text


def test_package_sort_warns_if_a_define_hides_a_missing_module(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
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
    config = VectraConfig()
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
        ("`timescale 10ns/1ps", "`timescale 1ps/1ps", "missing_cell u();"),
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
    inputs = SourceList(tuple(files.values()), "synth", tops=("top",))
    assert sort_packages(inputs).files[0].name == "words.sv"
    assert "changed compiler settings for package words" in caplog.text


@pytest.mark.parametrize("enabled", [True, False])
def test_no_top_preserves_soft_ip_and_library_lookup_is_lazy(tmp_path: Path, enabled: bool) -> None:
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
    config = VectraConfig(rtl=RtlOptions(sort_packages=enabled))
    library = source_list(catalog, recipe, config=config)
    assert not library.tops
    assert library.files == (root / "top.sv", root / "unused.sv")
    selected = source_list(catalog, recipe, target="synth", config=config)
    assert selected.files == library.files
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
        _layout=SourceLayout(groups=(SourceOrderBlock(files[:1]), SourceOrderBlock(files[1:]))),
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
        incdirs=(tmp_path,),
        _layout=SourceLayout(groups=(SourceOrderBlock(files),)),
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
        _layout=SourceLayout(groups=(SourceOrderBlock(files[:1]), SourceOrderBlock(files[1:]))),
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
        files, "synth", tops=("top",), _layout=SourceLayout(groups=(SourceOrderBlock(files),))
    )
    ordered = sort_packages(inputs)
    assert ordered.files == inputs.files
    assert run_slang(ordered).diagnostics


def test_unrelated_pragma_does_not_block_package_sorting(tmp_path: Path) -> None:
    paths = write_files(
        tmp_path,
        {
            "top.sv": "module top; import words::*;\n`pragma diagnostic push\nendmodule\n",
            "words.sv": "package words; typedef int word_t; endpackage\n",
        },
    )
    inputs = SourceList(tuple(paths.values()), "synth", tops=("top",))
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
        _layout=SourceLayout(
            groups=(
                SourceOrderBlock(files[:1]),
                SourceOrderBlock(files[1:]),
            )
        ),
    )
    assert sort_packages(inputs).files == files
    assert "import of package 'words' before its declaration" in caplog.text
    assert "missing_cell" not in caplog.text


@pytest.mark.parametrize(
    "binding", ["import types::cfg;", "import types::*;", "typedef types::cfg cfg;"]
)
def test_scoped_class_reference_does_not_create_a_package_cycle(
    tmp_path: Path, binding: str
) -> None:
    files = write_files(
        tmp_path,
        {
            "types.sv": "package types; class cfg; localparam int N=3; endclass endpackage\n",
            "words.sv": f"package words; {binding} localparam int SIZE=cfg::N; endpackage\n",
            "cfg.sv": "package cfg; import words::*; localparam int N=SIZE; endpackage\n",
            "top.sv": "module top; int x=cfg::N; endmodule\n",
        },
    )
    inputs = SourceList(tuple(files.values()), "sim", tops=("top",))
    ordered = sort_packages(inputs)
    assert ordered.files == inputs.files
    assert not run_slang(ordered).diagnostics


def test_imported_class_in_a_module_does_not_require_a_later_package(tmp_path: Path) -> None:
    files = write_files(
        tmp_path,
        {
            "types.sv": "package types; class cfg; localparam int N=3; endclass endpackage\n",
            "top.sv": "module top; import types::cfg; int x=cfg::N; endmodule\n",
            "cfg.sv": "package cfg; localparam int N=4; endpackage\n",
        },
    )
    assert not run_slang(SourceList(tuple(files.values()), "sim", tops=("top",))).diagnostics


def test_changed_import_after_move_warns_without_retrying(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    files = write_files(
        tmp_path,
        {
            "first.sv": "`define F\nmodule top; endmodule\n",
            "p.sv": "package p;\n`ifndef F\nimport q::*;\n`endif\nendpackage\n",
            "q.sv": "package q; endpackage\n",
        },
    )
    result = sort_packages(SourceList(tuple(files.values()), "default", tops=("top",)))
    assert result.files == (files["p.sv"], files["q.sv"], files["first.sv"])
    assert any("conditional imports" in msg for msg in run_slang(result).order_warnings)
    assert "conditional imports" in caplog.text
    assert "package 'q' before its declaration" in caplog.text


def test_report_distinguishes_order_and_design_problems(tmp_path: Path) -> None:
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
    quiet = run_slang(inputs)
    report = run_slang(replace(inputs, slang=SlangOptions(warnings=True)))
    assert not quiet.design_warnings
    assert quiet.diagnostics == report.diagnostics
    assert "before its declaration" in report.order_errors[0]
    assert "undeclared identifier 'bad'" in report.design_errors[0]
    assert any("truncates" in item for item in report.design_warnings)
    assert report.diagnostics == report.order_errors + report.design_errors


def test_generated_package_inventory_uses_only_pyslang(tmp_path: Path) -> None:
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
    manual = source_list(catalog, recipe, config=VectraConfig(rtl=RtlOptions(sort_packages=False)))
    inputs = source_list(catalog, recipe)
    assert inputs.files == sort_packages(manual).files
    assert inputs.files[:2] == (root / "defs.svh", root / "lib/words.sv")
    assert inputs.package_files == (root / "lib/words.sv",)
    assert not run_slang(inputs).diagnostics


def test_sort_rejects_top_disabled_by_package_move(tmp_path: Path) -> None:
    prefix, package = tmp_path / "defs.sv", tmp_path / "pkg.sv"
    prefix.write_text("`define ENABLE\n")
    package.write_text("package words; endpackage\n`ifdef ENABLE\nmodule top; endmodule\n`endif\n")
    inputs = SourceList((prefix, package), "sim", tops=("top",))
    assert not run_slang(inputs).failed
    with pytest.raises(InvalidPackage, match="No RTL declarations for 'top'"):
        sort_packages(inputs)


def test_single_file_inventory_without_top_uses_active_declarations(tmp_path: Path) -> None:
    source = tmp_path / "lib.sv"
    source.write_text('`ifdef ENABLE\n`include "words.svh"\n`endif\n')
    (tmp_path / "words.svh").write_text("package words; endpackage\n")
    inputs = SourceList((source,), "sim", incdirs=(tmp_path,))
    assert not sort_packages(inputs).package_files
    assert sort_packages(replace(inputs, defines=("ENABLE",))).package_files == (source,)
    source.write_text("`ifdef ENABLE\npackage words; endpackage\n`endif\n")
    assert not sort_packages(inputs).package_files


@pytest.mark.parametrize("compat_vcs", [False, True])
def test_driver_errors_survive_disabled_warnings(tmp_path: Path, compat_vcs: bool) -> None:
    path = tmp_path / "top.sv"
    path.write_text("module top; initial $nosuchfunction; endmodule\n")
    inputs = SourceList((path,), "sim", tops=("top",), slang=SlangOptions(compat_vcs=compat_vcs))
    report = run_slang(inputs)
    assert report.failed
    assert [issue.code for issue in report.issues] == ["UnknownSystemName"]
    assert "error: unknown system name" in report.design_errors[0]
