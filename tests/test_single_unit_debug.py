"""Native Slang diagnostics stay independent of Vectra debug logging."""

import logging
from dataclasses import replace
from pathlib import Path

import pytest

from tests.rtl_corpus.projects import resolve
from vectra._internal.rtl.resolution.ordering import sort_packages
from vectra._internal.rtl.tools.slang import run_slang


@pytest.fixture(autouse=True)
def enable_debug(caplog: pytest.LogCaptureFixture) -> None:
    pytest.importorskip("pyslang")
    caplog.set_level(logging.DEBUG, logger="vectra._internal.rtl.tools.slang")


def test_unselected_models_do_not_hide_slang_errors(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    ordered = sort_packages(resolve(tmp_path, "library"))
    assert not run_slang(ordered)
    assert "unknown module 'delay_model'" in capfd.readouterr().err


def test_include_events_do_not_produce_vectra_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert run_slang(resolve(tmp_path, "header-events", "extra"))
    assert "Include events" not in caplog.text


def test_native_missing_define(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    sources = resolve(tmp_path, "unit-import", "called")
    assert not run_slang(sources)
    stderr = capfd.readouterr().err
    assert "a_top.sv:2:" in stderr and "SIZE" in stderr
    assert "is defined later" not in stderr


def test_large_input_preview_omits_define_values(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    sources = resolve(tmp_path, "soft-unit", "typed", size=128)
    inputs = replace(sources, defines=(*sources.defines, "EXAMPLE=87654321"))
    ordered = sort_packages(inputs)
    run_slang(ordered)
    assert ordered.defines == inputs.defines
    assert "EXAMPLE" not in caplog.text
    assert "87654321" not in caplog.text


def test_unexpected_binding_failure_retains_the_traceback(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    sources = resolve(tmp_path, "unit-import", "called")

    def fail(*_args: object) -> None:
        raise RuntimeError("unexpected compiler failure")

    monkeypatch.setattr("pyslang.driver.Driver.parseAllSources", fail)
    with pytest.raises(RuntimeError, match="unexpected compiler failure"):
        run_slang(sources)
    assert "Traceback" not in caplog.text
