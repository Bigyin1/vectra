"""PySlang checks the final source list without changing its order."""

import base64
from dataclasses import replace
from pathlib import Path
from sys import modules
from unittest.mock import patch

import pytest

from vectra._internal.rtl.model import OmittedFileset, SourceLayout
from vectra._internal.rtl.slang.driver import compile_sources
from vectra._internal.rtl.slang.snapshot import package_changes
from vectra.api.config import SlangOptions
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.rtl import SourceList
from vectra.api.slang import (
    SlangReport,
    run_slang,
    sort_packages,
)


@pytest.fixture(autouse=True)
def require_pyslang() -> None:
    pytest.importorskip("pyslang")


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("single_unit", [True, False])
def test_slang_api_returns_diagnostics_without_writing_cli_report(
    tmp_path: Path, single_unit: bool
) -> None:
    report_path = tmp_path / "reports" / "slang.yaml"
    top = _write(tmp_path, "top.sv", "module top; import words::*; missing_cell u(); endmodule")
    package = _write(tmp_path, "words.sv", "package words; endpackage")
    sources = SourceList(
        (top, package),
        "synth",
        tops=("top",),
        single_unit=single_unit,
        slang=SlangOptions(report=report_path),
    )
    ordered = sort_packages(sources)
    assert ordered.files == (package, top)
    report = run_slang(ordered)
    assert report.failed
    assert any(issue.code == "UnknownModule" for issue in report.issues)
    assert not report_path.parent.exists()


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
    ordered = sort_packages(sources)
    assert ordered.files == (package, top)
    assert ordered.vlibs == libraries
    assert compile_sources(ordered).missing == {"secret", "hidden", "typo"}
    errors = run_slang(ordered).diagnostics
    assert len(errors) == 1 and "typo" in errors[0]
    complete = replace(ordered, blackboxes=(*ordered.blackboxes, "typo"))
    assert not run_slang(complete).diagnostics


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
        _layout=SourceLayout(
            omitted_filesets=(OmittedFileset(Ref("ip.top/1.0"), "models", (spare,)),)
        ),
    )
    with patch.object(SyntaxTree, "fromFile", wraps=SyntaxTree.fromFile) as reader:
        assert run_slang(sources) == SlangReport()
        reader.assert_not_called()
    with pytest.raises(InvalidPackage, match="top outside blackbox"):
        run_slang(replace(sources, files=(ram,), tops=("ram_A",)))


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
        _layout=SourceLayout(
            omitted_filesets=(OmittedFileset(Ref("ip.top/1.0"), "models", (ordinary, model, cell)),)
        ),
    )
    with patch.object(SyntaxTree, "fromFile", wraps=SyntaxTree.fromFile) as reader:
        result = run_slang(sources)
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
        run_slang(SourceList((model,), "sim", tops=("model",), encrypted_files=(model,)))


def test_default_timescale_preserves_explicit_scales_and_errors(tmp_path: Path) -> None:
    pkg = _write(tmp_path, "types.sv", "package types; endpackage")
    top = _write(tmp_path, "top.sv", "`timescale 10ns/1ns\nmodule top; endmodule")
    sources = SourceList((pkg, top), "sim", tops=("top",))
    assert not run_slang(sources).diagnostics
    model = compile_sources(sources).model
    assert str(model.getPackage("types").timeScale) == "1ns / 1ps"
    assert str(model.getDefinitions()[0].timeScale) == "10ns / 1ns"

    invalid = _write(tmp_path, "invalid.sv", "`timescale 1ps/1ns\nmodule top; endmodule")
    report = run_slang(replace(sources, files=(invalid,)))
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
    assert run_slang(sources) == SlangReport()


def test_single_unit_reports_macro_used_before_definition(tmp_path: Path) -> None:
    macro = _write(tmp_path, "macros.svh", "`define WIDTH 4")
    top = _write(tmp_path, "top.sv", "module top; logic [`WIDTH-1:0] value; endmodule")
    unused = _write(tmp_path, "unused.sv", "module unused; endmodule")
    result = run_slang(SourceList((top, macro, unused), "default", tops=("top",)))

    assert any("top.sv:1:" in error and "unknown macro" in error for error in result.diagnostics)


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

    result = run_slang(
        SourceList(
            (top,),
            "default",
            incdirs=(definition.parent,),
            tops=("top",),
            blackboxes=("abstract_macro",),
            _layout=SourceLayout(
                omitted_filesets=(OmittedFileset(Ref("ip.top/1.0"), "models", (excluded, decoy)),)
            ),
        )
    )
    if typo:
        (error,) = result.diagnostics
        assert "unknown module 'misspelled'" in error
    else:
        assert result == SlangReport()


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
        _layout=SourceLayout(
            omitted_filesets=(OmittedFileset(Ref("ip.top/1.0"), "models", (omitted,)),)
        ),
    )

    (error,) = run_slang(sources).diagnostics

    assert "unknown module 'memory_model'" in error


def test_single_unit_still_reports_errors_other_than_unknown_modules(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; omitted a(); int invalid = ; endmodule")
    result = run_slang(SourceList((top,), "default", tops=("top",), blackboxes=("omitted",)))
    assert any("expected expression" in error for error in result.diagnostics)


def test_single_unit_preserves_all_files_without_a_selected_top(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    unused = _write(tmp_path, "unused.sv", "module unused; endmodule")
    sources = SourceList((top, unused), "default")
    with pytest.raises(InvalidPackage, match="requires a top"):
        run_slang(sources)
    assert sort_packages(sources) == sources
    top.write_text("module top; missing x(); endmodule")
    assert run_slang(replace(sources, tops=("top",))).diagnostics
    with pytest.raises(InvalidPackage, match="No RTL declarations for 'typo'"):
        run_slang(replace(sources, tops=("typo",)))


def test_single_unit_does_not_expand_a_literal_wildcard(tmp_path: Path) -> None:
    path = tmp_path / "top*.sv"
    with pytest.raises(InvalidPackage, match="cannot pass this path literally"):
        run_slang(SourceList((path,), "default", tops=("top",)))


def test_single_unit_requires_sources() -> None:
    with pytest.raises(InvalidPackage, match="requires HDL sources"):
        run_slang(SourceList((), "default", tops=("top",)))


def test_single_unit_explains_binding_import_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    monkeypatch.setitem(modules, "pyslang.driver", None)
    with pytest.raises(InvalidPackage, match=r"requires PySlang.*import failed"):
        run_slang(SourceList((top,), "default", tops=("top",)))


@pytest.mark.parametrize(
    ("declaration", "initial", "changed"),
    [
        ("parameter int WIDTH = `ARG;", "0", "1"),
        ("localparam int WIDTH = `ARG;", "8", "16"),
        ("parameter type WIDTH = `ARG;", "byte", "int"),
    ],
)
def test_package_snapshot_checks_known_values(
    tmp_path: Path, declaration: str, initial: str, changed: str
) -> None:
    package = _write(tmp_path, "words.sv", f"package words; {declaration} endpackage")
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    sources = SourceList((package, top), "synth", tops=("top",), defines=(f"ARG={initial}",))
    original = compile_sources(sources).model
    unchanged = compile_sources(sources).model
    modified = compile_sources(replace(sources, defines=(f"ARG={changed}",))).model
    assert not list(package_changes(original, unchanged))
    assert next(package_changes(original, modified)) == "changed the value or type of words::WIDTH"


def test_repair_keeps_checking_other_parameters_in_the_same_declaration(tmp_path: Path) -> None:
    package = _write(
        tmp_path, "words.sv", "package words; localparam int KEEP = `KNOWN, FIX = `LATE; endpackage"
    )
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    sources = SourceList((package, top), "synth", tops=("top",), defines=("KNOWN=0",))
    original = compile_sources(sources).model
    changed = compile_sources(replace(sources, defines=("KNOWN=1", "LATE=8"))).model
    assert next(package_changes(original, changed)) == "changed the value or type of words::KEEP"


def test_parse_limit_counts_each_file_separately(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    first = _write(tmp_path, "one.sv", "wire first = ;\n" * 30)
    second = _write(tmp_path, "two.sv", "wire second = ;\n" * 30)
    sources = SourceList((top, first, second), "sim", tops=("top",))
    report = run_slang(sources)
    assert len(report.diagnostics) >= 60
    assert "ParseErrorLimit" not in {i.code for i in report.issues}


def test_parse_limit_identifies_included_file_and_preserves_inputs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    top = _write(tmp_path, "top.sv", '`include "bad.svh"\nmodule top; endmodule')
    header = _write(tmp_path, "bad.svh", "wire x = ;\n" * 60)
    spare = _write(tmp_path, "spare.sv", "module spare; endmodule")
    sources = SourceList((top, spare), "sim", incdirs=(tmp_path,), tops=("top",))
    report = run_slang(sources)
    (issue,) = report.issues
    assert issue.code == "ParseErrorLimit"
    assert issue.file == str(header)
    assert issue.hint and "encrypted" not in issue.hint
    assert sort_packages(sources) == sources
    assert "bad.svh" in caplog.text
    assert "Keeping original inputs" in caplog.text


@pytest.mark.parametrize("library", [False, True])
def test_base64_stops_before_elaboration(tmp_path: Path, *, library: bool) -> None:
    from pyslang.driver import Driver

    top = _write(tmp_path, "top.sv", "module top; vendor u(); endmodule")
    encoded = base64.encodebytes(bytes(range(256)) * 32).decode("ascii")
    model = _write(tmp_path, "cells/vendor.v", encoded)
    spare = _write(tmp_path, "spare.sv", "module spare; endmodule")
    sources = SourceList(
        (top, spare) if library else (top, model),
        "sim",
        tops=("top",),
        vlibs=(model.parent,) if library else (),
    )
    with patch.object(Driver, "createCompilation", side_effect=AssertionError):
        report = run_slang(sources)
        assert sort_packages(sources) == sources
    (issue,) = report.issues
    assert issue.file == str(model)
    assert issue.hint and "Base64" in issue.hint


def test_many_unknown_modules_do_not_trigger_parse_limit(tmp_path: Path) -> None:
    instances = "\n".join(f"missing u{i}();" for i in range(60))
    top = _write(tmp_path, "top.sv", f"module top;\n{instances}\nendmodule")
    report = run_slang(SourceList((top,), "sim", tops=("top",)))
    assert {issue.code for issue in report.issues} == {"UnknownModule"}
