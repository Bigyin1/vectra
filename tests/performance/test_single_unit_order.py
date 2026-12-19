"""Measure single-unit ordering on resolved HDL inputs, without Conan or setup I/O."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from pytest_benchmark.fixture import BenchmarkFixture
from vectra_rtl import SourceList, sort_packages
from vectra_rtl._internal.slang.pipeline import check_sources

from tests.rtl_corpus.projects import resolve

pytestmark = pytest.mark.performance


def _measure(benchmark: BenchmarkFixture, inputs: SourceList) -> SourceList:
    with patch.object(Path, "read_bytes", autospec=True, side_effect=Path.read_bytes) as reads:
        expected = sort_packages(inputs)
    assert [call.args[0] for call in reads.call_args_list] == list(inputs._analysis_files)
    benchmark.extra_info.update(input_files=len(inputs.files), reads=reads.call_count)
    ordered: SourceList = benchmark.pedantic(sort_packages, args=(inputs,), rounds=5)
    assert ordered == expected
    assert not check_sources(ordered).diagnostics
    return ordered


@pytest.mark.benchmark(group="single-unit-corpus")
@pytest.mark.parametrize("target", ["capture", "calibrated"])
@pytest.mark.parametrize("headers", [False, True], ids=("listed", "headers"))
def test_acquisition_order(
    benchmark: BenchmarkFixture, tmp_path: Path, target: str, *, headers: bool
) -> None:
    inputs = resolve(tmp_path, "acquisition", f"{target}_headers" if headers else target)
    ordered = _measure(benchmark, inputs)

    assert len(ordered.files) == len(inputs.files)
    assert tuple(path.stem for path in ordered.package_files) == (
        ("acquisition_scale_pkg", "measurement_pkg") if headers else ("measurement_pkg",)
    )


@pytest.mark.benchmark(group="single-unit-corpus")
@pytest.mark.parametrize("prepared", [False, True], ids=("raw", "already-ordered"))
def test_packet_router_order(
    benchmark: BenchmarkFixture, tmp_path: Path, *, prepared: bool
) -> None:
    inputs = resolve(tmp_path, "packet-router")
    if prepared:
        inputs = sort_packages(inputs)
    ordered = _measure(benchmark, inputs)

    if prepared:
        assert ordered == inputs
    else:
        assert ordered.files != inputs.files
        assert ordered.files[0] == inputs.files[0]
        assert set(ordered.files) == set(inputs.files)


@pytest.mark.benchmark(group="single-unit-package-chain")
@pytest.mark.parametrize("depth", [16, 64, 256])
def test_reverse_package_chain(benchmark: BenchmarkFixture, tmp_path: Path, depth: int) -> None:
    inputs = resolve(tmp_path, "package-chain", size=depth)
    assert len(inputs.package_files) == depth

    ordered = _measure(benchmark, inputs)
    assert ordered.files == inputs.files[::-1]


@pytest.mark.benchmark(group="single-unit-guarded-includes")
@pytest.mark.parametrize("depth", [3, 6, 9, 20])
def test_guarded_include_diamonds(benchmark: BenchmarkFixture, tmp_path: Path, depth: int) -> None:
    # At every level two different headers share the next guarded header.
    inputs = resolve(tmp_path, "guarded-includes", size=depth)
    headers = list((tmp_path / "guarded-includes/rtl").glob("*.svh"))
    assert len(headers) == 3 * depth + 1
    benchmark.extra_info["headers"] = len(headers)

    assert _measure(benchmark, inputs) == inputs


@pytest.mark.benchmark(group="single-unit-sparse-macros")
@pytest.mark.parametrize("target", ["synth", "typed"])
@pytest.mark.parametrize("size", [128, 1024])
@pytest.mark.parametrize("prepared", [False, True], ids=("raw", "already-ordered"))
def test_sparse_macro_pipeline(
    benchmark: BenchmarkFixture, tmp_path: Path, target: str, size: int, *, prepared: bool
) -> None:
    inputs = resolve(tmp_path, "soft-unit", target, size=size)
    if prepared:
        inputs = sort_packages(inputs)
    ordered = _measure(benchmark, inputs)
    assert ordered.files[0].name == "reset.svh"
    stages = [path for path in ordered.files if path.parent.name == "stages"]
    assert stages == sorted(stages)
    assert len(stages) == size
    if target == "typed":
        names = [path.name for path in ordered.files]
        assert names.index("word_pkg.sv") < names.index("typed_top.sv")
    if prepared:
        assert ordered == inputs


def test_only_the_explicit_check_compiles(tmp_path: Path) -> None:
    from pyslang.driver import Driver

    with patch("pyslang.driver.Driver", wraps=Driver) as driver:
        inputs = resolve(tmp_path, "package-chain", size=128)
        ordered = sort_packages(inputs)
        driver.assert_not_called()
        assert not check_sources(ordered).diagnostics
        driver.assert_called_once_with()


def test_only_validation_opens_omitted_models_for_a_ready_list(tmp_path: Path) -> None:
    from pyslang.syntax import SyntaxTree

    ready = sort_packages(resolve(tmp_path, "library"))
    with patch.object(SyntaxTree, "fromFile", wraps=SyntaxTree.fromFile) as parse:
        assert sort_packages(ready) == ready
        parse.assert_not_called()
        assert not check_sources(ready).diagnostics
    models = [Path(call.args[0]).name for call in parse.call_args_list]
    assert models.count("delay_model.sv") == 1
