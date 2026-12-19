"""Debug reports for real single-unit ordering decisions."""

import logging
from dataclasses import replace
from pathlib import Path

import pytest
from vectra_rtl import sort_packages
from vectra_rtl._internal.slang.pipeline import check_sources

from tests.rtl_corpus.projects import resolve


@pytest.fixture(autouse=True)
def enable_debug(caplog: pytest.LogCaptureFixture) -> None:
    pytest.importorskip("pyslang")
    caplog.set_level(logging.DEBUG, logger="vectra.api.slang")


def test_debug_explains_library_and_model_decisions(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    ordered = sort_packages(resolve(tmp_path, "library"))
    assert not check_sources(ordered).diagnostics
    assert "delay_model from fixture.library/1.0, File Set 'models' (target synth)" in caplog.text
    assert "Slang errors after omission filtering: 0" in caplog.text
    caplog.clear()
    assert not check_sources(replace(ordered, blackboxes=("delay_model",))).diagnostics
    assert "Blackboxed: 1 [delay_model]" in caplog.text
    assert check_sources(
        replace(ordered, _layout=replace(ordered._layout, omitted_filesets=()))
    ).diagnostics
    assert "Unresolved: 1 [delay_model]" in caplog.text


def test_include_events_explain_textual_headers(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    check_sources(sort_packages(resolve(tmp_path, "header-events", "extra")))
    assert "Include events: entered=1 skipped=3" in caplog.text


def test_debug_reports_missing_define(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    sources = resolve(tmp_path, "unit-import", "called")
    check_sources(sort_packages(sources))
    assert "UnknownDirective" in caplog.text
    assert "slang finished in" in caplog.text


def test_large_input_preview_omits_define_values(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    sources = resolve(tmp_path, "soft-unit", "typed", size=128)
    inputs = replace(sources, defines=(*sources.defines, "EXAMPLE=87654321"))
    check_sources(sort_packages(inputs))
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
        check_sources(sources)
    assert "slang failed unexpectedly" in caplog.text
    assert "Traceback (most recent call last)" in caplog.text
    assert "RuntimeError: unexpected compiler failure" in caplog.text
