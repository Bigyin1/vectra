"""PySlang checks the final source list without changing its order."""

from pathlib import Path
from sys import modules

import pytest

from vectra.api.errors import InvalidPackage
from vectra.api.rtl import SourceList
from vectra.api.single_unit import SingleUnitReport, validate_single_unit


@pytest.fixture(autouse=True)
def require_pyslang() -> None:
    pytest.importorskip("pyslang")


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    return path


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


def test_single_unit_reports_macro_used_before_definition(tmp_path: Path) -> None:
    macro = _write(tmp_path, "macros.svh", "`define WIDTH 4")
    top = _write(tmp_path, "top.sv", "module top; logic [`WIDTH-1:0] value; endmodule")
    unused = _write(tmp_path, "unused.sv", "module unused; endmodule")
    result = validate_single_unit(SourceList((top, macro, unused), "default", tops=("top",)))

    assert any("top.sv:1:" in error and "unknown macro" in error for error in result.diagnostics)
    assert result.unused_files == result.unused_vlibs == ()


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
def test_single_unit_ignores_only_known_excluded_module_names(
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
            excluded_files=(excluded, decoy),
            blackboxes=("abstract_macro",),
        )
    )
    if typo:
        (error,) = result.diagnostics
        assert "unknown module 'misspelled'" in error
    else:
        assert result == SingleUnitReport()


def test_single_unit_still_reports_errors_other_than_unknown_modules(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; omitted a(); int invalid = ; endmodule")
    result = validate_single_unit(
        SourceList((top,), "default", tops=("top",), blackboxes=("omitted",))
    )
    assert any("expected expression" in error for error in result.diagnostics)


def test_single_unit_requires_a_top(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    with pytest.raises(InvalidPackage, match="Select a top"):
        validate_single_unit(SourceList((top,), "default"))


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
    with pytest.raises(InvalidPackage, match=r"pip install.*vectra\[slang\].*import failed"):
        validate_single_unit(SourceList((top,), "default", tops=("top",)))
