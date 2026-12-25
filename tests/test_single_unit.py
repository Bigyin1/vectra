"""PySlang checks the final source list without changing its order."""

from dataclasses import replace
from pathlib import Path
from sys import modules

import pytest

from vectra._internal.errors import InvalidPackage
from vectra._internal.rtl.model import SourceList
from vectra._internal.rtl.resolution.ordering import sort_packages
from vectra._internal.rtl.tools.slang import run_slang


@pytest.fixture(autouse=True)
def require_pyslang() -> None:
    pytest.importorskip("pyslang")


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("single_unit", [True, False])
def test_slang_api_prints_diagnostics_without_writing_cli_report(
    tmp_path: Path, single_unit: bool, capfd: pytest.CaptureFixture[str]
) -> None:
    report_path = tmp_path / "reports" / "slang.yaml"
    top = _write(tmp_path, "top.sv", "module top; import words::*; missing_cell u(); endmodule")
    package = _write(tmp_path, "words.sv", "package words; endpackage")
    sources = SourceList(
        (top, package),
        "synth",
        tops=("top",),
        tools={"slang": {"single_unit": single_unit}},
    )
    ordered = sort_packages(sources)
    assert ordered.files == (package, top)
    assert not run_slang(ordered)
    assert "unknown module 'missing_cell'" in capfd.readouterr().err
    assert not report_path.parent.exists()


def test_blackbox_libraries_skip_both_driver_flags_and_keep_unknown_errors(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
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
        blackbox_vlibs=libraries,
        blackboxes=("secret", "hidden"),
    )
    ordered = sort_packages(sources)
    assert ordered.files == (package, top)
    assert ordered.vlibs == libraries
    assert not run_slang(ordered)
    diagnostics = capfd.readouterr().err
    for name in ("secret", "hidden", "typo"):
        assert f"unknown module '{name}'" in diagnostics
    assert "secret.v:" not in diagnostics and "hidden.v:" not in diagnostics
    assert run_slang(ordered, args=["--ignore-unknown-modules"])


def test_blackbox_model_cannot_also_be_an_ordinary_input(tmp_path: Path) -> None:
    model = _write(tmp_path, "vendor/model.v", "")
    with pytest.raises(InvalidPackage, match="missing from files"):
        SourceList((), "sim", blackbox_files=(model,))
    with pytest.raises(InvalidPackage, match="missing from vlibs"):
        SourceList((), "sim", blackbox_vlibs=(model,))
    with pytest.raises(InvalidPackage, match="also selected by ordinary add"):
        SourceList((model,), "sim", vlibs=(model,), blackbox_vlibs=(model,))
    with pytest.raises(InvalidPackage, match="visible via library directory"):
        SourceList((), "sim", vlibs=(model, model.parent), blackbox_vlibs=(model,))
    with pytest.raises(InvalidPackage, match="visible via library directory"):
        SourceList((model,), "sim", vlibs=(model.parent,), blackbox_files=(model,))
    with pytest.raises(InvalidPackage, match="outside blackbox"):
        run_slang(SourceList((model,), "sim", tops=("model",), blackbox_files=(model,)))


def test_default_timescale_preserves_explicit_scales_and_errors(tmp_path: Path) -> None:
    pkg = _write(tmp_path, "types.sv", "package types; endpackage")
    top = _write(tmp_path, "top.sv", "`timescale 10ns/1ns\nmodule top; endmodule")
    sources = SourceList((pkg, top), "sim", tops=("top",))
    assert not run_slang(sources)
    assert run_slang(sources, args=["--timescale", "1ns/1ps"])

    invalid = _write(tmp_path, "invalid.sv", "`timescale 1ps/1ns\nmodule top; endmodule")
    assert not run_slang(replace(sources, files=(invalid,)), args=["--timescale", "1ns/1ps"])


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
        "synth",
        incdirs=(tmp_path / "include width",),
        defines=("BUILD_WIDTH=4",),
        tops=("top",),
    )
    assert run_slang(sources)
    assert not run_slang(replace(sources, tools={"slang": {"single_unit": False}}))


def test_single_unit_preserves_all_files_without_a_selected_top(tmp_path: Path) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    unused = _write(tmp_path, "unused.sv", "module unused; endmodule")
    sources = SourceList((top, unused), "synth")
    with pytest.raises(InvalidPackage, match="requires a top"):
        run_slang(sources)
    assert sort_packages(sources) == sources
    top.write_text("module top; missing x(); endmodule")
    assert not run_slang(replace(sources, tops=("top",)))
    assert not run_slang(replace(sources, tops=("typo",)))


def test_single_unit_does_not_expand_a_literal_wildcard(tmp_path: Path) -> None:
    path = tmp_path / "top*.sv"
    with pytest.raises(InvalidPackage, match="cannot pass this path literally"):
        run_slang(SourceList((path,), "synth", tops=("top",)))


def test_single_unit_requires_sources() -> None:
    with pytest.raises(InvalidPackage, match="requires RTL files"):
        run_slang(SourceList((), "synth", tops=("top",)))


def test_single_unit_explains_binding_import_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    top = _write(tmp_path, "top.sv", "module top; endmodule")
    monkeypatch.setitem(modules, "pyslang.driver", None)
    with pytest.raises(InvalidPackage, match=r"Install vectra\[slang\]"):
        run_slang(SourceList((top,), "synth", tops=("top",)))


def test_native_error_limit(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    top = _write(tmp_path, "top.sv", "module top; missing1 a(); missing2 b(); endmodule")
    inputs = SourceList((top,), "sim", tops=("top",))
    assert not run_slang(inputs, args=["--error-limit", "1"])
    errors = capfd.readouterr().err
    assert errors.count("unknown module") == 1
    assert "--error-limit" in errors
