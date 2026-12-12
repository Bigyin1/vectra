"""Measure single-unit ordering on resolved HDL inputs, without Conan or setup I/O."""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

from tests.rtl_corpus.projects import resolve
from vectra.api.errors import InvalidPackage
from vectra.api.rtl import SourceList
from vectra.api.single_unit import order_single_unit, validate_single_unit

pytestmark = pytest.mark.performance


def _measure(
    benchmark: BenchmarkFixture, inputs: SourceList, *, max_compilations: int
) -> SourceList:
    from pyslang import SourceManager
    from pyslang.driver import Driver
    from pyslang.syntax import SyntaxTree

    # Count calls across the Python/Slang boundary in a separate warm-up.
    read_source = SourceManager.readSource
    reads = 0
    cached = 0
    read_header = SourceManager.readHeader
    lookups = 0
    line_number = SourceManager.getLineNumber
    locations = 0

    def counted_source(manager: SourceManager, path: str) -> object:
        nonlocal reads, cached
        if manager.isCached(path):
            cached += 1
        else:
            reads += 1
        return read_source(manager, path)

    def counted_location(*args: object, **kwargs: object) -> object:
        nonlocal locations
        locations += 1
        return line_number(*args, **kwargs)

    def counted_lookup(*args: object, **kwargs: object) -> object:
        nonlocal lookups
        lookups += 1
        return read_header(*args, **kwargs)

    with (
        patch("pyslang.driver.Driver", wraps=Driver) as driver,
        patch.object(SyntaxTree, "fromBuffers", wraps=SyntaxTree.fromBuffers) as reparse,
        patch.object(SourceManager, "readSource", counted_source),
        patch.object(SourceManager, "readHeader", counted_lookup),
        patch.object(SourceManager, "getLineNumber", counted_location),
    ):
        expected = order_single_unit(inputs)
    assert 1 <= driver.call_count + reparse.call_count <= max_compilations
    benchmark.extra_info.update(
        pyslang=version("pyslang-py310"),
        networkx=version("networkx"),
        input_files=len(inputs.files),
        output_files=len(expected.files),
        compilations=driver.call_count + reparse.call_count,
        cached_sources=cached,
        header_lookups=lookups,
        uncached_sources=reads,
        location_lookups=locations,
    )
    ordered: SourceList = benchmark.pedantic(order_single_unit, args=(inputs,), rounds=5)
    assert ordered == expected
    assert not validate_single_unit(ordered).diagnostics
    return ordered


@pytest.mark.benchmark(group="single-unit-corpus")
@pytest.mark.parametrize("target", ["capture", "calibrated"])
@pytest.mark.parametrize("discover", [False, True], ids=("listed", "discovered"))
def test_acquisition_order(
    benchmark: BenchmarkFixture, tmp_path: Path, target: str, *, discover: bool
) -> None:
    inputs = resolve(tmp_path, "acquisition", f"{target}_auto" if discover else target)
    ordered = _measure(benchmark, inputs, max_compilations=5 if discover else 2)

    assert len(ordered.files) == len(inputs.files) + int(discover)
    assert tuple(path.stem for path in ordered.package_files) == (
        ("acquisition_scale_pkg", "measurement_pkg") if discover else ("measurement_pkg",)
    )


@pytest.mark.benchmark(group="single-unit-corpus")
@pytest.mark.parametrize("prepared", [False, True], ids=("raw", "already-ordered"))
def test_packet_router_order(
    benchmark: BenchmarkFixture, tmp_path: Path, *, prepared: bool
) -> None:
    inputs = resolve(tmp_path, "packet-router")
    if prepared:
        inputs = order_single_unit(inputs)
    ordered = _measure(benchmark, inputs, max_compilations=1 if prepared else 3)

    if prepared:
        assert ordered == inputs
    else:
        assert set(ordered.files) - set(inputs.files) == {
            tmp_path / "packet-router/rtl/config/reset.svh"
        }


@pytest.mark.benchmark(group="single-unit-macro-fanout")
@pytest.mark.parametrize("width", [64, 256, 1024])
def test_one_macro_many_consumers(benchmark: BenchmarkFixture, tmp_path: Path, width: int) -> None:
    inputs = resolve(tmp_path, "fanout", size=width)
    assert len(inputs.files) == width + 2
    assert inputs.files[-1].name == "z_width.sv"

    ordered = _measure(benchmark, inputs, max_compilations=2)
    assert ordered.files == (inputs.files[-1], *inputs.files[:-1])


@pytest.mark.benchmark(group="single-unit-package-chain")
@pytest.mark.parametrize("depth", [16, 64, 256])
def test_reverse_package_chain(benchmark: BenchmarkFixture, tmp_path: Path, depth: int) -> None:
    inputs = resolve(tmp_path, "package-chain", size=depth)
    assert len(inputs.package_files) == depth

    ordered = _measure(benchmark, inputs, max_compilations=2)
    assert ordered.files == inputs.files[::-1]


@pytest.mark.benchmark(group="single-unit-guarded-includes")
@pytest.mark.parametrize("depth", [3, 6, 9, 20])
def test_guarded_include_diamonds(benchmark: BenchmarkFixture, tmp_path: Path, depth: int) -> None:
    # At every level two different headers share the next guarded header.
    inputs = resolve(tmp_path, "guarded-includes", size=depth)
    headers = list((tmp_path / "guarded-includes/rtl").glob("*.svh"))
    assert len(headers) == 3 * depth + 1
    benchmark.extra_info["headers"] = len(headers)

    assert _measure(benchmark, inputs, max_compilations=1) == inputs
    assert benchmark.extra_info["header_lookups"] <= 2 * len(headers)
    # A cached header path can still hide exponential expansion of its directives.
    assert benchmark.extra_info["location_lookups"] <= 4 * len(headers)


@pytest.mark.parametrize("depth", [3, 4], ids=("last-trial", "over-budget"))
def test_combined_trial_limit(tmp_path: Path, depth: int) -> None:
    """One initial compile plus at most four trials shared by header discovery and repair."""
    from pyslang.driver import Driver
    from pyslang.syntax import SyntaxTree

    inputs = resolve(tmp_path, "trial-limit", size=depth)
    with (
        patch("pyslang.driver.Driver", wraps=Driver) as driver,
        patch.object(SyntaxTree, "fromBuffers", wraps=SyntaxTree.fromBuffers) as reparse,
    ):
        if depth == 4:
            with pytest.raises(
                InvalidPackage, match=r"limit of 4 trials.*reordering files.*sources.yaml"
            ):
                order_single_unit(inputs)
        else:
            ordered = order_single_unit(inputs)
            assert len(ordered.package_files) == depth
            assert ordered.files[-1].name == "a_top.sv"
    assert driver.call_count == 1
    assert reparse.call_count == 4


@pytest.mark.benchmark(group="single-unit-header-search")
@pytest.mark.parametrize("target", ["explicit", "synth"], ids=["explicit", "auto"])
@pytest.mark.parametrize("spares", [64, 256, 1024])
def test_header_search(
    benchmark: BenchmarkFixture, tmp_path: Path, target: str, spares: int
) -> None:
    inputs = resolve(tmp_path, "header-search", target, size=spares)
    directory = tmp_path / "header-search/rtl/include"
    assert len(list(directory.glob("*.svh"))) == spares + 1
    assert bool(inputs.incdirs) == (target == "explicit")

    ordered = _measure(benchmark, inputs, max_compilations=1)
    assert ordered.incdirs == (directory,)
    assert ordered.files == (tmp_path / "header-search/rtl/top.sv",)


@pytest.mark.benchmark(group="single-unit-sparse-macros")
@pytest.mark.parametrize("target", ["synth", "typed"])
@pytest.mark.parametrize("size", [128, 1024])
@pytest.mark.parametrize("prepared", [False, True], ids=("raw", "already-ordered"))
def test_sparse_macro_pipeline(
    benchmark: BenchmarkFixture, tmp_path: Path, target: str, size: int, *, prepared: bool
) -> None:
    inputs = resolve(tmp_path, "soft-unit", target, size=size)
    if prepared:
        inputs = order_single_unit(inputs)
    ordered = _measure(benchmark, inputs, max_compilations=1 if prepared else 2)
    # Only the macro provider and its consumer need a separate lexer pass.
    assert benchmark.extra_info["uncached_sources"] <= 2
    assert benchmark.extra_info["cached_sources"] == (0 if prepared else len(inputs.files))
    assert ordered.files[0].name == "reset.svh"
    stages = [path for path in ordered.files if path.parent.name == "stages"]
    assert stages == sorted(stages)
    assert len(stages) == size
    if target == "typed":
        names = [path.name for path in ordered.files]
        assert names.index("word_pkg.sv") < names.index("typed_top.sv")
    if prepared:
        assert ordered == inputs


@pytest.mark.parametrize("packages_only", [True, False])
def test_narrow_reuses_the_sorted_compilation(tmp_path: Path, *, packages_only: bool) -> None:
    from pyslang.driver import Driver
    from pyslang.syntax import SyntaxTree

    inputs = resolve(tmp_path, "package-chain", size=128)
    for sources in (inputs, order_single_unit(inputs)):
        with (
            patch("pyslang.driver.Driver", wraps=Driver) as driver,
            patch.object(SyntaxTree, "fromBuffers", wraps=SyntaxTree.fromBuffers) as reparse,
        ):
            ordered = order_single_unit(sources, packages_only=packages_only, narrow=True)
        assert driver.call_count == 1
        assert reparse.call_count == int(sources.files != ordered.files)
        assert not validate_single_unit(ordered).diagnostics


def test_order_checks_omitted_models_once_for_a_ready_list(tmp_path: Path) -> None:
    from pyslang.syntax import SyntaxTree

    ready = order_single_unit(resolve(tmp_path, "library"))
    with patch.object(SyntaxTree, "fromFile", wraps=SyntaxTree.fromFile) as parse:
        assert order_single_unit(ready) == ready
    models = [Path(call.args[0]).name for call in parse.call_args_list]
    assert models.count("delay_model.sv") == 1
