"""PySlang checks the final source list without changing its order."""

import base64
from dataclasses import replace
from pathlib import Path
from sys import modules
from unittest.mock import patch

import pytest

from tests.rtl_corpus.projects import resolve
from vectra._internal.rtl.single_unit import reduction
from vectra._internal.rtl.single_unit.compiler import compile_sources
from vectra._internal.rtl.single_unit.snapshot import package_change
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.rtl import SourceList, _OmittedFileset
from vectra.api.single_unit import (
    SingleUnitReport,
    narrow_single_unit,
    sort_packages,
    validate_single_unit,
)


@pytest.fixture(autouse=True)
def require_pyslang() -> None:
    pytest.importorskip("pyslang")


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    return path


def test_encrypted_libraries_skip_both_driver_flags_and_keep_unknown_errors(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; secret a(); hidden b(); typo c(); endmodule")
    package = _write(tmp_path, "pkg.sv", "package pkg; endpackage")
    model = _write(tmp_path, "secret.v", "module secret; int a = ; endmodule")
    directory = _write(tmp_path, "models/hidden.v", "module hidden; int a = ; endmodule").parent
    libraries = (model, directory)
    sources = SourceList(
        (top, package),
        "sim",
        tops=("top",),
        vlibs=libraries,
        encrypted_vlibs=libraries,
        blackboxes=("secret", "hidden"),
    )
    ordered = sort_packages(sources, narrow=True)
    assert ordered.files == (package, top)
    assert ordered.vlibs == libraries
    assert compile_sources(ordered).missing == {"secret", "hidden", "typo"}
    errors = validate_single_unit(ordered).diagnostics
    assert len(errors) == 1 and "typo" in errors[0]
    complete = replace(ordered, blackboxes=(*ordered.blackboxes, "typo"))
    assert validate_single_unit(complete).unused_skipped_reason == "encrypted_inputs"
    assert narrow_single_unit(complete) == complete


def test_blackbox_glob_avoids_omission_scan_and_preserves_headers(tmp_path: Path) -> None:
    from pyslang.syntax import SyntaxTree

    top = _write(tmp_path, "top.sv", "module top; ram_A a(); endmodule")
    ram = _write(tmp_path, "ram.v", "invalid model body")
    spare = _write(tmp_path, "spare.v", "module spare; endmodule")
    header = _write(tmp_path, "inc/params.vh", "")
    sources = SourceList(
        (top, ram),
        "default",
        tops=("top",),
        blackbox_files=(ram,),
        blackboxes=("ram_*",),
        incdirs=(header.parent,),
        _omitted_filesets=(_OmittedFileset(Ref("ip.top/1.0"), "models", (spare,)),),
    )
    with patch.object(SyntaxTree, "fromFile", wraps=SyntaxTree.fromFile) as reader:
        assert validate_single_unit(sources) == SingleUnitReport()
        reader.assert_not_called()
    with pytest.raises(InvalidPackage, match="top outside blackbox"):
        validate_single_unit(replace(sources, files=(ram,), tops=("ram_A",)))


def test_encrypted_tree_is_skipped_during_library_and_omission_lookups(tmp_path: Path) -> None:
    from pyslang.syntax import SyntaxTree

    top = _write(tmp_path, "top.sv", "module top; secret a(); hidden b(); omitted c(); endmodule")
    library = tmp_path / "encrypted"
    model = _write(library, "bundle/secret.v", "module secret; endmodule")
    cell = _write(library, "cells/hidden.v", "module hidden; endmodule")
    excluded = _write(library, "excluded.v", "module omitted; endmodule")
    ordinary = _write(tmp_path, "other.v", "module omitted; endmodule")
    sources = SourceList(
        (top,),
        "sim",
        tops=("top",),
        vlibs=(library, model, cell.parent),
        encrypted_vlibs=(library,),
        excluded_files=(excluded,),
        _omitted_filesets=(_OmittedFileset(Ref("ip.top/1.0"), "models", (ordinary, model, cell)),),
    )
    with patch.object(SyntaxTree, "fromFile", wraps=SyntaxTree.fromFile) as reader:
        result = validate_single_unit(sources)
    assert [call.args[0] for call in reader.call_args_list] == [str(ordinary)]
    assert [item.code for item in result.issues] == ["UnknownModule", "UnknownModule"]
    with pytest.raises(InvalidPackage, match="also selected by ordinary add"):
        replace(sources, files=(top, model))


def test_encrypted_model_cannot_also_be_an_ordinary_input(tmp_path: Path) -> None:
    model = _write(tmp_path, "vendor/model.v", "")
    with pytest.raises(InvalidPackage, match="missing from files"):
        SourceList((), "sim", encrypted_files=(model,))
    with pytest.raises(InvalidPackage, match="missing from vlibs"):
        SourceList((), "sim", encrypted_vlibs=(model,))
    with pytest.raises(InvalidPackage, match="also selected by ordinary add"):
        SourceList((model,), "sim", vlibs=(model,), encrypted_vlibs=(model,))
    with pytest.raises(InvalidPackage, match="visible via library directory"):
        SourceList((), "sim", vlibs=(model, model.parent), encrypted_vlibs=(model,))
    with pytest.raises(InvalidPackage, match="visible via library directory"):
        SourceList((model,), "sim", vlibs=(model.parent,), encrypted_files=(model,))
    with pytest.raises(InvalidPackage, match="unencrypted RTL source"):
        validate_single_unit(SourceList((model,), "sim", tops=("model",), encrypted_files=(model,)))


def test_default_timescale_preserves_explicit_scales_and_errors(tmp_path: Path) -> None:
    pkg = _write(tmp_path, "types.sv", "package types; endpackage")
    top = _write(tmp_path, "top.sv", "`timescale 10ns/1ns\nmodule top; endmodule")
    sources = SourceList((pkg, top), "sim", tops=("top",))
    assert not validate_single_unit(sources).diagnostics
    model = compile_sources(sources).model
    assert str(model.getPackage("types").timeScale) == "1ns / 1ps"
    assert str(model.getDefinitions()[0].timeScale) == "10ns / 1ns"

    invalid = _write(tmp_path, "invalid.sv", "`timescale 1ps/1ns\nmodule top; endmodule")
    report = validate_single_unit(replace(sources, files=(invalid,)))
    assert any("time precision" in error for error in report.diagnostics)


def test_single_unit_uses_cross_file_macros_packages_and_includes(tmp_path: Path) -> None:
    _write(tmp_path, "include width/params.svh", "`define EXTRA 2")
    macro = _write(tmp_path, "macros.sv", "`define WIDTH (`BUILD_WIDTH + `EXTRA)")
    package = _write(
        tmp_path, "types.sv", "package types; typedef logic [`WIDTH-1:0] word_t; endpackage"
    )
    top = _write(tmp_path, "top [0] 'quoted' $.sv", "module top; types::word_t value; endmodule")
    include = _write(tmp_path, "include_first.svh", '`include "params.svh"')
    sources = SourceList(
        (include, macro, package, top),
        "default",
        incdirs=(tmp_path / "include width",),
        defines=("BUILD_WIDTH=4",),
        tops=("top",),
    )
    assert validate_single_unit(sources) == SingleUnitReport()


def test_narrow_only_incdirs_tracks_nested_includes_and_search_order(tmp_path: Path) -> None:
    top = _write(
        tmp_path,
        "top.sv",
        '`define HEADER "sub/defs.svh"\n`include `HEADER\n`include `HEADER\n'
        '`ifdef EXTRA\n`include "optional.svh"\n`endif\n'
        "module top; logic [`WIDTH-1:0] data; endmodule",
    )
    _write(tmp_path, "inc/sub/defs.svh", '`ifndef DONE\n`define DONE\n`include "width.vh"\n`endif')
    width = _write(tmp_path, "first/width.vh", "`define WIDTH 4").parent
    shadow = _write(tmp_path, "second/width.vh", "`define WIDTH 8").parent
    extra = _write(tmp_path, "extra/optional.svh", "`define FEATURE").parent
    inc = tmp_path / "inc"
    sources = SourceList(
        (top,), "sim", tops=("top",), incdirs=(width, extra, inc, shadow, inc / "sub")
    )

    assert validate_single_unit(sources) == SingleUnitReport(
        unused_incdirs=(extra, shadow, inc / "sub")
    )
    assert narrow_single_unit(sources) == replace(sources, incdirs=(width, inc))
    enabled = replace(sources, defines=("EXTRA",))
    assert narrow_single_unit(enabled).incdirs == (width, extra, inc)


def test_incdirs_for_library_and_explicit_headers(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; child u(); endmodule")
    lib = _write(tmp_path, "lib/child.sv", '`include "model.svh"\nmodule child; endmodule')
    model = _write(tmp_path, "include/model.svh", "`define MODEL")
    header = _write(tmp_path, "shared/globals.svh", "`define GLOBAL")
    sources = SourceList(
        (header, top),
        "sim",
        tops=("top",),
        vlibs=(lib.parent,),
        incdirs=(header.parent, model.parent),
    )
    assert validate_single_unit(sources) == SingleUnitReport(unused_incdirs=(header.parent,))
    assert narrow_single_unit(sources) == replace(sources, incdirs=(model.parent,))


@pytest.mark.parametrize("filename", ["original.svh", "alias.svh"])
def test_narrow_keeps_uncertain_include_paths(tmp_path: Path, filename: str) -> None:
    top = _write(tmp_path, "top.sv", '`include "alias.svh"\nmodule top; endmodule')
    original = _write(tmp_path, f"external/{filename}", "`define GLOBAL")
    inc = tmp_path / "include"
    inc.mkdir()
    (inc / "alias.svh").symlink_to(original)
    sources = SourceList((top,), "sim", tops=("top",), incdirs=(inc,))
    assert validate_single_unit(sources) == SingleUnitReport()
    assert narrow_single_unit(sources) == sources


def test_local_and_absolute_headers_do_not_need_unrelated_incdirs(tmp_path: Path) -> None:
    _write(tmp_path, "src/local.svh", "`define LOCAL")
    absolute = _write(tmp_path, "other/shared.svh", "`define ABSOLUTE")
    top = _write(
        tmp_path,
        "src/top.sv",
        f'`include "local.svh"\n`include "{absolute}"\nmodule top; endmodule',
    )
    sources = SourceList((top,), "sim", tops=("top",), incdirs=(absolute.parent,), tool_cwd=None)
    assert validate_single_unit(sources) == SingleUnitReport(unused_incdirs=sources.incdirs)
    assert narrow_single_unit(sources) == replace(sources, incdirs=())


@pytest.mark.parametrize("local_on_path", [False, True])
def test_local_header_preserves_matching_tool_search_paths(
    tmp_path: Path, *, local_on_path: bool
) -> None:
    top = _write(tmp_path, "src/top.sv", '`include "sub/width.svh"\nmodule top; endmodule')
    _write(tmp_path, "src/sub/width.svh", "`define WIDTH 4")
    _write(tmp_path, "inc/sub/width.svh", "`define WIDTH 8")
    spare = _write(tmp_path, "spare/width.svh", "`define WIDTH 16").parent
    keep = (tmp_path / "inc", top.parent) if local_on_path else (tmp_path / "inc",)
    sources = SourceList((top,), "sim", tops=("top",), incdirs=(spare, *keep), tool_cwd=None)

    assert validate_single_unit(sources) == SingleUnitReport(unused_incdirs=(spare,))
    assert narrow_single_unit(sources) == replace(sources, incdirs=keep)


def test_include_guard_with_two_spellings_keeps_both_search_roots(tmp_path: Path) -> None:
    top = _write(
        tmp_path, "top.sv", '`include "sub/defs.svh"\n`include "defs.svh"\nmodule top; endmodule'
    )
    _write(tmp_path, "inc/sub/defs.svh", "`ifndef DEFS\n`define DEFS\n`endif")
    unused = _write(tmp_path, "unused.sv", "module unused; endmodule")
    spare = _write(tmp_path, "spare/other.svh", "`define EXTRA").parent
    keep = (tmp_path / "inc", tmp_path / "inc/sub")
    sources = SourceList((top, unused), "sim", tops=("top",), incdirs=(*keep, spare))

    assert validate_single_unit(sources) == SingleUnitReport(
        unused_files=(unused,), unused_incdirs=(spare,)
    )
    assert narrow_single_unit(sources) == replace(sources, files=(top,), incdirs=keep)


def test_single_unit_reports_macro_used_before_definition(tmp_path: Path) -> None:
    macro = _write(tmp_path, "macros.svh", "`define WIDTH 4")
    top = _write(tmp_path, "top.sv", "module top; logic [`WIDTH-1:0] value; endmodule")
    unused = _write(tmp_path, "unused.sv", "module unused; endmodule")
    result = validate_single_unit(SourceList((top, macro, unused), "default", tops=("top",)))

    assert any("top.sv:1:" in error and "unknown macro" in error for error in result.diagnostics)
    assert result.unused_files == result.unused_vlibs == ()


@pytest.mark.parametrize("single_unit", [True, False])
@pytest.mark.parametrize(
    "monitor",
    [
        "checker monitor(input logic clk); assert property (@(posedge clk) 1); endchecker",
        "module monitor(input logic clk); assert property (@(posedge clk) 1); endmodule",
    ],
)
def test_narrow_preserves_bind_without_target_instances(
    tmp_path: Path, monitor: str, *, single_unit: bool
) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    dut = _write(tmp_path, "design.sv", "module dut; logic clk; endmodule")
    checks = _write(tmp_path, "checks.sv", monitor)
    binding = _write(tmp_path, "bind.sv", "bind dut monitor check_clk(.*);")
    spare = _write(tmp_path, "spare.sv", "module spare; endmodule")
    inputs = SourceList(
        (top, dut, checks, binding, spare), "sim", tops=("top",), single_unit=single_unit
    )

    assert validate_single_unit(inputs) == SingleUnitReport(unused_files=(spare,))
    assert narrow_single_unit(inputs).files == (top, dut, checks, binding)


def test_narrow_keeps_nested_bind_and_ignores_instance_name_collisions(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; dut u(); endmodule")
    dut = _write(tmp_path, "dut.sv", "module dut; endmodule")
    checks = _write(tmp_path, "checks.sv", "module monitor; endmodule")
    binding = _write(tmp_path, "bind.sv", "module binder; bind top.u monitor m(); endmodule")
    spare = _write(tmp_path, "spare.sv", "module u; endmodule")
    inputs = SourceList((top, dut, checks, binding, spare), "sim", tops=("top",))

    assert validate_single_unit(inputs) == SingleUnitReport(unused_files=(spare,))
    assert narrow_single_unit(inputs).files == (top, dut, checks, binding)


def test_narrow_uses_preprocessed_binds_and_keeps_target_library(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    dut = _write(tmp_path, "lib.sv", "module dut; endmodule")
    checks = _write(tmp_path, "checks.sv", "module monitor; endmodule")
    binding = _write(tmp_path, "bind.sv", "`ifdef CHECKS\nbind `TARGET monitor m();\n`endif")
    spare = _write(tmp_path, "spare.sv", "module spare; endmodule")
    inputs = SourceList((top, checks, binding, spare), "sim", tops=("top",), vlibs=(dut,))

    enabled = replace(inputs, defines=("CHECKS", "TARGET=dut"))
    assert validate_single_unit(enabled) == SingleUnitReport(unused_files=(spare,))
    assert narrow_single_unit(enabled) == replace(enabled, files=(top, checks, binding))
    assert narrow_single_unit(inputs) == replace(inputs, files=(top, binding), vlibs=())


def test_single_unit_reports_unused_modules_and_verilog_libraries(tmp_path: Path) -> None:
    top = _write(
        tmp_path,
        "top.sv",
        "module top; from_dir a(); from_file b(); constants::word_t word; endmodule",
    )
    unused = _write(tmp_path, "unused.sv", "module unused; endmodule")
    used_dir = _write(tmp_path, "used-dir/from_dir.v", "module from_dir; endmodule").parent
    spare_dir = _write(tmp_path, "unused-dir/never.sv", "module never; endmodule").parent
    used_file = _write(tmp_path, "used-file.sv", "module from_file; endmodule")
    unused_file = _write(tmp_path, "unused-file.sv", "module spare_lib; endmodule")
    package = _write(
        tmp_path, "package-lib.sv", "package constants; typedef logic word_t; endpackage"
    )
    result = validate_single_unit(
        SourceList(
            (top, unused),
            "default",
            vlibs=(used_dir, spare_dir, used_file, unused_file, package),
            tops=("top",),
        )
    )
    assert result == SingleUnitReport(unused_files=(unused,), unused_vlibs=(spare_dir, unused_file))


@pytest.mark.parametrize("typo", [False, True])
def test_single_unit_ignores_only_known_intentionally_omitted_module_names(
    tmp_path: Path, *, typo: bool
) -> None:
    definition = _write(tmp_path, "include/selection.svh", "`define SELECTED")
    excluded = _write(
        tmp_path,
        "not_the_module_name.sv",
        '`include "selection.svh"\n`ifdef SELECTED\nmodule omitted; endmodule\n`endif',
    )
    decoy = _write(tmp_path, "misspelled.sv", "// module misspelled; endmodule")
    unknown = "misspelled c();" if typo else ""
    top = _write(
        tmp_path,
        "top.sv",
        f"module top; omitted a(); abstract_macro b(); {unknown} endmodule",
    )

    result = validate_single_unit(
        SourceList(
            (top,),
            "default",
            incdirs=(definition.parent,),
            tops=("top",),
            blackboxes=("abstract_macro",),
            _omitted_filesets=(_OmittedFileset(Ref("ip.top/1.0"), "models", (excluded, decoy)),),
        )
    )
    if typo:
        (error,) = result.diagnostics
        assert "unknown module 'misspelled'" in error
    else:
        assert result == SingleUnitReport()


@pytest.mark.parametrize("active_library", [False, True], ids=("explicit-exclude", "library"))
def test_single_unit_unselected_fileset_cannot_hide_active_input_errors(
    tmp_path: Path, *, active_library: bool
) -> None:
    omitted = _write(tmp_path, "models/not_the_module_name.v", "module memory_model; endmodule")
    explicitly_excluded = _write(tmp_path, "alt.v", "module memory_model; endmodule")
    top = _write(tmp_path, "top.sv", "module top; memory_model mem(); endmodule")
    sources = SourceList(
        (top,),
        "synth",
        tops=("top",),
        vlibs=(omitted.parent,) if active_library else (),
        excluded_files=() if active_library else (explicitly_excluded,),
        _omitted_filesets=(_OmittedFileset(Ref("ip.top/1.0"), "models", (omitted,)),),
    )

    (error,) = validate_single_unit(sources).diagnostics

    assert "unknown module 'memory_model'" in error


def test_single_unit_still_reports_errors_other_than_unknown_modules(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; omitted a(); int invalid = ; endmodule")
    result = validate_single_unit(
        SourceList((top,), "default", tops=("top",), blackboxes=("omitted",))
    )
    assert any("expected expression" in error for error in result.diagnostics)


def test_single_unit_preserves_all_files_without_a_selected_top(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    unused = _write(tmp_path, "unused.sv", "module unused; endmodule")
    sources = SourceList((top, unused), "default")
    with pytest.raises(InvalidPackage, match="requires a top"):
        validate_single_unit(sources)
    assert narrow_single_unit(sources) == sources
    top.write_text("module top; missing x(); endmodule")
    assert validate_single_unit(replace(sources, tops=("top",))).diagnostics
    with pytest.raises(InvalidPackage, match="No RTL declarations for 'typo'"):
        validate_single_unit(replace(sources, tops=("typo",)))


def test_single_unit_does_not_expand_a_literal_wildcard(tmp_path: Path) -> None:
    path = tmp_path / "top*.sv"
    with pytest.raises(InvalidPackage, match="cannot pass this path literally"):
        validate_single_unit(SourceList((path,), "default", tops=("top",)))


def test_single_unit_requires_sources() -> None:
    with pytest.raises(InvalidPackage, match="requires HDL sources"):
        validate_single_unit(SourceList((), "default", tops=("top",)))


def test_single_unit_explains_binding_import_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    monkeypatch.setitem(modules, "pyslang.driver", None)
    with pytest.raises(InvalidPackage, match=r"requires PySlang.*import failed"):
        validate_single_unit(SourceList((top,), "default", tops=("top",)))


def test_narrow_single_unit_omits_unused_sources_and_vlibs(tmp_path: Path) -> None:
    files = {
        name: _write(tmp_path, name, text)
        for name, text in {
            "empty.sv": "// no declarations",
            "unused_define.svh": "`define UNUSED 2",
            "width.svh": "`define WIDTH `BUILD_WIDTH",
            "used_pkg.sv": "package used_pkg; typedef logic [`WIDTH-1:0] word_t; endpackage",
            "unused_pkg.sv": "package unused_pkg; typedef logic spare_t; endpackage",
            "unused.sv": "module unused; unused_pkg::spare_t word; spare backup(); endmodule",
            "top.sv": ("module top; used_pkg::word_t word; from_dir u(); from_file v(); endmodule"),
        }.items()
    }
    libraries = (
        _write(tmp_path, "spare_dir/spare.v", "module spare; endmodule").parent,
        _write(tmp_path, "needed_dir/from_dir.v", "module from_dir; endmodule").parent,
        _write(tmp_path, "extra.v", "module extra; endmodule"),
        _write(tmp_path, "needed.v", "module from_file; endmodule"),
    )
    sources = SourceList(
        tuple(files.values()),
        "synth",
        tops=("top",),
        defines=("BUILD_WIDTH=5",),
        package_files=(files["used_pkg.sv"], files["unused_pkg.sv"]),
        vlibs=libraries,
    )

    assert narrow_single_unit(sources) == replace(
        sources,
        files=tuple(path for name, path in files.items() if name != "unused.sv"),
        vlibs=(libraries[1], libraries[3]),
    )
    assert sources.files == tuple(files.values())


def test_search_directory_is_independent_of_direct_files_and_includes(tmp_path: Path) -> None:
    top = _write(
        tmp_path, "top.sv", '`include "params.svh"\nmodule top; cell_a a(); cell_b b(); endmodule'
    )
    _write(tmp_path, "include/params.svh", "`define CELL_WIDTH 8")
    direct = _write(tmp_path, "direct/cells.v", "module cell_a; endmodule")
    used = _write(tmp_path, "search/cell_b.v", "module cell_b; endmodule").parent
    spare = _write(tmp_path, "later/cell_b.v", "module cell_b; endmodule").parent
    libs = (tmp_path, direct.parent, direct, used, spare, tmp_path / "include")
    inputs = SourceList((top,), "synth", tops=("top",), incdirs=(tmp_path / "include",), vlibs=libs)
    assert validate_single_unit(inputs).unused_vlibs == (
        tmp_path,
        direct.parent,
        spare,
        tmp_path / "include",
    )
    assert narrow_single_unit(inputs) == replace(inputs, vlibs=(direct, used))


def test_search_directory_with_external_symlink_has_uncertain_origin(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; cell_a a(); endmodule")
    model = _write(tmp_path, "shared/cells.v", "module cell_a; endmodule")
    library = tmp_path / "cells"
    library.mkdir()
    (library / "cell_a.v").symlink_to(model)
    unused = _write(tmp_path, "spare.v", "module spare; endmodule")
    sources = SourceList((top,), "synth", tops=("top",), vlibs=(library, unused))
    assert validate_single_unit(sources) == SingleUnitReport(unused_vlibs=(unused,))
    assert narrow_single_unit(sources) == replace(sources, vlibs=(library,))


def test_narrow_single_unit_batches_unused_technology_and_standard_cells(tmp_path: Path) -> None:
    sources = resolve(tmp_path, "cell-bank")
    assert len(sources.files) == 65

    with patch.object(reduction, "compile_sources", wraps=compile_sources) as compile_calls:
        result = narrow_single_unit(sources)

    assert [path.stem for path in result.files] == ["cells_7", "stdlib_13", "top"]
    assert compile_calls.call_count == 2


@pytest.mark.parametrize("library", [False, True])
def test_narrow_preserves_user_defined_primitives(tmp_path: Path, *, library: bool) -> None:
    primitive = _write(
        tmp_path,
        "inv.v",
        "primitive inv (y, a); output y; input a; table 0 : 1; 1 : 0; endtable endprimitive",
    )
    top = _write(tmp_path, "top.sv", "module top; wire x,y; inv u(x,y); endmodule")
    package = _write(tmp_path, "types.sv", "package types; endpackage")
    spare = _write(tmp_path, "spare.sv", "module spare; endmodule")
    files = (top, package) if library else (top, primitive, package)
    sources = SourceList(
        (*files, spare), "sim", tops=("top",), vlibs=(tmp_path,) if library else ()
    )

    assert validate_single_unit(sources) == SingleUnitReport(unused_files=(spare,))
    assert narrow_single_unit(sources) == replace(sources, files=files)
    ordered = sort_packages(sources, narrow=True)
    assert ordered.files == (package, *files[:-1])
    assert not validate_single_unit(ordered).diagnostics


@pytest.mark.parametrize(
    "model",
    [
        "`timescale 1ns/1ps\nmodule hidden; endmodule",
        '`include "defs.svh"\nmodule hidden; endmodule',
        "package shared; endpackage module hidden; endmodule",
    ],
)
def test_narrow_removes_unrelated_cells_when_a_wrapper_loads_a_library(
    tmp_path: Path, model: str
) -> None:
    library = _write(tmp_path, "cells/hidden.v", model).parent
    inc = _write(tmp_path, "include/defs.svh", "`define WIDTH 4").parent
    wrapper = _write(tmp_path, "wrapper.sv", "module wrapper; hidden i(); endmodule")
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    spare = _write(tmp_path, "spare.sv", "module spare; endmodule")
    inputs = SourceList(
        (wrapper, top, spare), "sim", tops=("top",), vlibs=(library,), incdirs=(inc,)
    )
    assert not validate_single_unit(inputs).diagnostics
    with patch.object(reduction, "compile_sources", wraps=compile_sources) as compile_calls:
        result = narrow_single_unit(inputs)
    assert result.files == (wrapper, top)
    assert result.vlibs == (library,)
    assert not validate_single_unit(result).diagnostics
    if "`include" in model:
        assert result.incdirs == (inc,)
        assert compile_calls.call_count == 3  # original, full, independent files
    else:
        assert result.incdirs == ()
        assert compile_calls.call_count == 5  # also try files alone and then remove incdirs


@pytest.mark.parametrize("single_unit", [True, False])
def test_bad_vlib_keeps_its_diagnostics_without_blocking_files_or_incdirs(
    tmp_path: Path, *, single_unit: bool
) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    spare = _write(tmp_path, "unused.sv", "module unused; endmodule")
    lib = _write(tmp_path, "broken.v", "module broken; wire x = ; endmodule")
    inc = _write(tmp_path, "include/spare.vh", "`define SPARE").parent
    original = SourceList(
        (top, spare), "sim", tops=("top",), incdirs=(inc,), vlibs=(lib,), single_unit=single_unit
    )
    errors = validate_single_unit(original).diagnostics
    assert errors
    with patch.object(reduction, "compile_sources", wraps=compile_sources) as calls:
        result = narrow_single_unit(original)
    assert result == replace(original, files=(top,), incdirs=())
    assert validate_single_unit(result).diagnostics == errors
    assert [call.args[0] for call in calls.call_args_list] == [
        original,
        replace(original, files=(top,), vlibs=(), incdirs=()),
        replace(original, files=(top,)),
        replace(original, files=(top,), vlibs=()),
        result,
    ]


def test_rejected_files_still_allow_cumulative_library_and_include_removal(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    broken = _write(tmp_path, "broken.sv", "module broken; int n = ; endmodule")
    lib = _write(tmp_path, "lib/spare.v", "module spare; endmodule").parent
    inc = _write(tmp_path, "inc/spare.vh", "`define SPARE").parent
    original = SourceList((top, broken), "sim", tops=("top",), incdirs=(inc,), vlibs=(lib,))
    errors = validate_single_unit(original).diagnostics
    assert errors
    result = narrow_single_unit(original)
    assert result == replace(original, vlibs=(), incdirs=())
    assert validate_single_unit(result).diagnostics == errors


@pytest.mark.parametrize("has_files", [False, True])
def test_only_library_removal_fails_without_repeated_trials(
    tmp_path: Path, *, has_files: bool
) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    spare = _write(tmp_path, "unused.sv", "module spare; endmodule")
    lib = _write(tmp_path, "lib.sv", "module lib; int x = ; endmodule")
    inc = _write(tmp_path, "include/spare.vh", "`define SPARE").parent
    files = (top, spare) if has_files else (top,)
    directories = () if has_files else (inc,)
    original = SourceList(files, "sim", tops=("top",), incdirs=directories, vlibs=(lib,))
    with patch.object(reduction, "compile_sources", wraps=compile_sources) as calls:
        result = narrow_single_unit(original)
    assert result == replace(original, files=(top,), incdirs=())
    trials = [call.args[0] for call in calls.call_args_list]
    assert len(trials) == len(set(trials)) == (3 if has_files else 4)


def test_rejected_incdir_does_not_restore_removed_library(tmp_path: Path) -> None:
    inc = _write(tmp_path, "include/width.svh", "`define WIDTH 4").parent
    top = _write(
        tmp_path, "top.sv", '`include "width.svh"\nmodule top; logic [`WIDTH:0] x; endmodule'
    )
    broken = _write(tmp_path, "broken.sv", "module broken; int n = ; endmodule")
    lib = _write(tmp_path, "lib/spare.v", "module spare; endmodule").parent
    original = SourceList((top, broken), "sim", tops=("top",), incdirs=(inc,), vlibs=(lib,))
    # Simulate a misclassified include directory. PySlang still validates every trial.
    with patch.object(reduction, "_unused_incdirs", return_value=(inc,)):
        result = narrow_single_unit(original)
    assert result == replace(original, vlibs=())
    assert validate_single_unit(result).diagnostics == validate_single_unit(original).diagnostics


@pytest.mark.parametrize("duplicate", [True, False])
def test_narrow_preserves_errors_while_removing_unrelated_cells(
    tmp_path: Path, *, duplicate: bool
) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    another = _write(tmp_path, "other.sv", "module other; endmodule")
    text = "module other; endmodule" if duplicate else "module broken; int n = ; endmodule"
    broken = _write(tmp_path, "broken.sv", text)
    spare = _write(tmp_path, "spare.sv", "module spare; endmodule")
    inputs = SourceList((top, another, broken, spare), "sim", tops=("top",))
    errors = validate_single_unit(inputs).diagnostics
    assert errors
    narrowed = narrow_single_unit(inputs)
    assert narrowed.files == ((top, another, broken) if duplicate else (top, broken))
    assert validate_single_unit(narrowed).diagnostics == errors


@pytest.mark.parametrize(
    ("declaration", "reference"),
    [
        ("package types; endpackage", "import types::*;"),
        ("package types; typedef logic word_t; endpackage", "types::word_t data;"),
        ("interface types; endinterface", "virtual types bus;"),
    ],
)
def test_narrow_preserves_types_loaded_through_library_search(
    tmp_path: Path, declaration: str, reference: str
) -> None:
    library = _write(tmp_path, "lib/types.sv", declaration)
    consumer = _write(tmp_path, "user.sv", f"module consumer; {reference} endmodule")
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    spare = _write(tmp_path, "spare.sv", "module spare; endmodule")
    sources = SourceList((consumer, top, spare), "sim", tops=("top",), vlibs=(library.parent,))

    assert not validate_single_unit(sources).diagnostics
    assert narrow_single_unit(sources) == replace(sources, files=(consumer, top))


@pytest.mark.parametrize("mismatch", [True, False])
def test_narrow_keeps_extern_module_implementation(tmp_path: Path, *, mismatch: bool) -> None:
    prototype = _write(tmp_path, "prototype.sv", "extern module device(input a);")
    ports = "input b" if mismatch else ".*"
    device = _write(tmp_path, "rtl.sv", f"module device({ports}); endmodule")
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    spare = _write(tmp_path, "spare.sv", "module spare; endmodule")
    sources = SourceList((prototype, device, top, spare), "sim", tops=("top",))

    errors = validate_single_unit(sources).diagnostics
    assert bool(errors) == mismatch
    result = narrow_single_unit(sources)
    assert result.files == (prototype, device, top)
    assert validate_single_unit(result).diagnostics == errors


def test_narrow_single_unit_reports_uncertain_library_removal(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    library = _write(
        tmp_path, "cells/hidden.v", "`default_nettype none\nmodule hidden; endmodule"
    ).parent
    spare = _write(tmp_path, "spare.sv", "module spare; hidden i(); endmodule")
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    sources = SourceList((spare, top), "default", tops=("top",), vlibs=(library,))

    assert narrow_single_unit(sources) is sources
    assert len(caplog.messages) == 1
    assert "Kept the original single-unit source list" in caplog.messages[0]
    assert str(library / "hidden.v") in caplog.messages[0]


def test_narrow_single_unit_preserves_macro_selection_when_both_branches_compile(
    tmp_path: Path,
) -> None:
    prelude = _write(tmp_path, "feature.svh", "`define FEATURE")
    unused = _write(tmp_path, "unused.sv", "module unused; endmodule")
    top = _write(
        tmp_path,
        "top.sv",
        """module top(output logic out);
`ifdef FEATURE
  assign out = 1'b1;
`else
  assign out = 1'b0;
`endif
endmodule""",
    )
    sources = SourceList((prelude, unused, top), "default", tops=("top",))

    assert not validate_single_unit(replace(sources, files=(top,))).diagnostics
    assert narrow_single_unit(sources).files == (prelude, top)


def test_narrow_single_unit_preserves_timescale_and_dpi_exports(tmp_path: Path) -> None:
    timing = _write(tmp_path, "time.sv", "`timescale 1ns/1ps")
    export = _write(
        tmp_path,
        "native.sv",
        'package native; export "DPI-C" function exported; '
        "function int exported(); return 1; endfunction endpackage",
    )
    top = _write(tmp_path, "top.sv", 'module top; initial #1 $display("started"); endmodule')
    sources = SourceList((timing, export, top), "default", tops=("top",))

    assert narrow_single_unit(sources) == sources


def test_narrow_single_unit_preserves_intentional_missing_modules(tmp_path: Path) -> None:
    omitted = _write(tmp_path, "excluded.sv", "module intentional; endmodule")
    top = _write(tmp_path, "top.sv", "module top; intentional a(); fixed b(); endmodule")
    unused = _write(tmp_path, "unused.sv", "module unused; endmodule")
    sources = SourceList(
        (unused, top),
        "default",
        tops=("top",),
        blackboxes=("fixed",),
        _omitted_filesets=(_OmittedFileset(Ref("ip.top/1.0"), "models", (omitted,)),),
    )
    assert narrow_single_unit(sources) == replace(sources, files=(top,))

    top.write_text("module top; intentional a(); fixed b(); typo c(); endmodule\n")
    result = narrow_single_unit(sources)
    assert result.files == (top,)
    (error,) = validate_single_unit(result).diagnostics
    assert "unknown module 'typo'" in error
    assert "intentional" not in error.splitlines()[0]


def test_narrow_rejects_removing_an_existing_error(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    top = _write(tmp_path, "top.sv", "module top; missing u(); endmodule")
    spare = _write(tmp_path, "spare.sv", "module spare; int invalid = ; endmodule")
    sources = SourceList((top, spare), "synth", tops=("top",))
    assert len(validate_single_unit(sources).diagnostics) == 2
    assert narrow_single_unit(sources) == sources
    assert "changed PySlang errors" in caplog.text


def test_narrow_keeps_inputs_if_a_requested_top_is_missing(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    spare = _write(tmp_path, "spare.sv", "module spare; endmodule")
    sources = SourceList((top, spare), "synth", tops=("top", "unresolved"))
    assert narrow_single_unit(sources) == sources


@pytest.mark.parametrize(
    ("declaration", "initial", "changed"),
    [
        ("parameter int WIDTH = `ARG;", "0", "1"),
        ("localparam int WIDTH = `ARG;", "8", "16"),
        ("parameter type WIDTH = `ARG;", "byte", "int"),
    ],
)
def test_package_snapshot_checks_known_values_even_when_repairing(
    tmp_path: Path, declaration: str, initial: str, changed: str
) -> None:
    package = _write(tmp_path, "words.sv", f"package words; {declaration} endpackage")
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    sources = SourceList((package, top), "synth", tops=("top",), defines=(f"ARG={initial}",))
    original = compile_sources(sources).model
    unchanged = compile_sources(sources).model
    modified = compile_sources(replace(sources, defines=(f"ARG={changed}",))).model
    assert package_change(original, unchanged) is None
    for repairing in (False, True):
        assert (
            package_change(original, modified, repairing=repairing)
            == "changed the value or type of words::WIDTH"
        )


def test_repair_keeps_checking_other_parameters_in_the_same_declaration(tmp_path: Path) -> None:
    package = _write(
        tmp_path, "words.sv", "package words; localparam int KEEP = `KNOWN, FIX = `LATE; endpackage"
    )
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    sources = SourceList((package, top), "synth", tops=("top",), defines=("KNOWN=0",))
    original = compile_sources(sources).model
    changed = compile_sources(replace(sources, defines=("KNOWN=1", "LATE=8"))).model
    assert (
        package_change(original, changed, repairing=True)
        == "changed the value or type of words::KEEP"
    )


def test_parse_limit_counts_each_file_separately(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    first = _write(tmp_path, "one.sv", "wire first = ;\n" * 30)
    second = _write(tmp_path, "two.sv", "wire second = ;\n" * 30)
    sources = SourceList((top, first, second), "sim", tops=("top",))
    report = validate_single_unit(sources)
    assert len(report.diagnostics) >= 60
    assert report.unused_skipped_reason == "compilation_errors"
    assert "ParseErrorLimit" not in {i.code for i in report.issues}


def test_parse_limit_identifies_included_file_and_preserves_inputs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    top = _write(tmp_path, "top.sv", '`include "bad.svh"\nmodule top; endmodule')
    header = _write(tmp_path, "bad.svh", "wire x = ;\n" * 60)
    sources = SourceList((top,), "sim", incdirs=(tmp_path,), tops=("top",))
    report = validate_single_unit(sources)
    (issue,) = report.issues
    assert issue.code == "ParseErrorLimit"
    assert issue.file == str(header)
    assert issue.hint and "encrypted" not in issue.hint
    assert narrow_single_unit(sources) == sources
    assert "bad.svh" in caplog.text
    assert "Keeping original inputs" in caplog.text


@pytest.mark.parametrize("library", [False, True])
def test_base64_stops_before_elaboration(tmp_path: Path, *, library: bool) -> None:
    from pyslang.driver import Driver

    top = _write(tmp_path, "top.sv", "module top; vendor u(); endmodule")
    encoded = base64.encodebytes(bytes(range(256)) * 32).decode("ascii")
    model = _write(tmp_path, "cells/vendor.v", encoded)
    sources = SourceList(
        (top,) if library else (top, model),
        "sim",
        tops=("top",),
        vlibs=(model.parent,) if library else (),
    )
    with patch.object(Driver, "createCompilation", side_effect=AssertionError):
        report = validate_single_unit(sources)
        assert sort_packages(sources, narrow=True) == sources
    (issue,) = report.issues
    assert issue.file == str(model)
    assert issue.hint and "Base64" in issue.hint
    assert report.unused_skipped_reason == "parse_error_limit"


def test_many_unknown_modules_do_not_trigger_parse_limit(tmp_path: Path) -> None:
    instances = "\n".join(f"missing u{i}();" for i in range(60))
    top = _write(tmp_path, "top.sv", f"module top;\n{instances}\nendmodule")
    report = validate_single_unit(SourceList((top,), "sim", tops=("top",)))
    assert report.unused_skipped_reason == "compilation_errors"
    assert {issue.code for issue in report.issues} == {"UnknownModule"}
