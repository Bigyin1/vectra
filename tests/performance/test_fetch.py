"""Measure a native Conan installation with a cold or populated disk cache."""

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

from tests.performance.support import Content, Registry, check_files
from vectra.api.catalog import Catalog

pytestmark = [pytest.mark.performance, pytest.mark.conan_remote]


@pytest.mark.parametrize("content", ["files", "scm", "mixed"])
@pytest.mark.parametrize("state", ["cold", "disk"])
def test_full_tree(
    benchmark: BenchmarkFixture, registry: Registry, content: Content, state: str
) -> None:
    dataset = registry.dataset("shared", 8, content)
    reader = registry.reader()
    if state == "disk":
        dataset.resolve(reader, install=True)

    def setup() -> tuple[tuple[Catalog], dict[str, bool]]:
        return (registry.reader() if state == "cold" else reader,), {"install": True}

    benchmark.extra_info.update(nodes=8, content=content, cache=state)
    graph = benchmark.pedantic(dataset.resolve, setup=setup, rounds=3)
    dataset.check(graph)
    check_files(graph.records)
