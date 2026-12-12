"""Debug reports for real single-unit ordering and narrowing decisions."""

import logging
from dataclasses import replace
from pathlib import Path

import pytest

from tests.rtl_corpus.projects import resolve
from vectra.api.errors import InvalidPackage
from vectra.api.single_unit import narrow_single_unit, sort_packages, validate_single_unit


@pytest.fixture(autouse=True)
def enable_debug(caplog: pytest.LogCaptureFixture) -> None:
    pytest.importorskip("pyslang")
    caplog.set_level(logging.DEBUG, logger="vectra.api.single_unit")


def test_repair_explains_diagnostics_and_dependency_edges(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    sources = resolve(tmp_path, "unit-import", "prepared")
    ordered = sort_packages(sources)
    assert ordered.files != sources.files
    assert "package data_pkg must precede its import" in caplog.text
    assert "z_pkg.sv #4 -> #1" in caplog.text
    assert "reuse buffers=True" in caplog.text
    assert "sort_packages finished in" in caplog.text


def test_debug_explains_library_and_model_decisions(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    ordered = sort_packages(resolve(tmp_path, "library"))
    narrowed = narrow_single_unit(ordered)
    assert len(narrowed.vlibs) == 1
    assert "delay_model from fixture.library/1.0, File Set 'models' (target synth)" in caplog.text
    assert "Single-unit errors after omission filtering: 0" in caplog.text
    assert "Unused vlib candidates: 1" in caplog.text
    assert "Reduction accepted: removed files=0 vlibs=1" in caplog.text
    caplog.clear()
    assert not validate_single_unit(replace(ordered, blackboxes=("delay_model",))).diagnostics
    assert "Blackboxed: 1 [delay_model]" in caplog.text
    assert validate_single_unit(replace(ordered, _omitted_filesets=())).diagnostics
    assert "Unresolved: 1 [delay_model]" in caplog.text


def test_include_events_explain_textual_headers(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    sort_packages(resolve(tmp_path, "header-events", "extra"))
    assert "Include events: entered=1 skipped=3" in caplog.text


def test_debug_reports_missing_define(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    sources = resolve(tmp_path, "unit-import", "called")
    with pytest.raises(InvalidPackage, match="SIZE"):
        sort_packages(sources)
    assert "a_top.sv:2:19 DiagCode(UnknownDirective)" in caplog.text
    assert "sort_packages stopped after" in caplog.text


def test_large_input_preview_omits_define_values(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    sources = resolve(tmp_path, "soft-unit", "typed", size=128)
    inputs = replace(sources, defines=(*sources.defines, "EXAMPLE=87654321"))
    ordered = sort_packages(inputs)
    assert ordered.defines == inputs.defines
    assert f"Files: {len(inputs.files)}" in caplog.messages
    assert f"... (+{len(inputs.files) - 12} more)" in caplog.messages
    assert "EXAMPLE" in caplog.text
    assert "87654321" not in caplog.text


def test_unexpected_binding_failure_retains_the_traceback(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    sources = resolve(tmp_path, "unit-import", "called")

    def fail(*_args: object) -> None:
        raise RuntimeError("unexpected compiler failure")

    monkeypatch.setattr("pyslang.driver.Driver.parseAllSources", fail)
    with pytest.raises(RuntimeError, match="unexpected compiler failure"):
        sort_packages(sources)
    assert "sort_packages failed unexpectedly" in caplog.text
    assert "Traceback (most recent call last)" in caplog.text
    assert "RuntimeError: unexpected compiler failure" in caplog.text
