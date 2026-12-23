"""Deterministic I/O budgets run separately from uninstrumented timing samples."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from conan.tools.scm import Git  # type: ignore[import-untyped]
from requests.sessions import Session

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from tests.performance.support import Registry, Shape, check_files
from vectra._internal.packages.recipe import StoredRecipe
from vectra._internal.publication import PackageInput

pytestmark = [pytest.mark.performance, pytest.mark.conan_remote]


@contextmanager
def recipe_reads() -> Iterator[MagicMock]:
    with patch.object(
        StoredRecipe, "__init__", autospec=True, side_effect=StoredRecipe.__init__
    ) as reads:
        yield reads
        references = [call.kwargs["reference"] for call in reads.call_args_list]
        assert len(references) == len(set(references)), (
            "Recipe read more than once in one operation"
        )


@pytest.mark.parametrize("shape", ["chain", "wide", "shared"])
@pytest.mark.parametrize("size", [8, 32])
def test_resolution_budget(registry: Registry, shape: Shape, size: int) -> None:
    dataset = registry.dataset(shape, size)
    reader = registry.reader()
    with (
        patch.object(reader._client, "run", wraps=reader._client.run) as commands,
        recipe_reads() as reads,
    ):
        dataset.check(dataset.resolve(reader))
    assert [call.args[:2] for call in commands.call_args_list] == [("graph", "info")]
    assert reads.call_count == size


def test_lock_keeps_revision_without_preselection(registry: Registry, tmp_path: Path) -> None:
    dataset = registry.dataset("chain", 2)
    reader = registry.reader()
    lock = dataset.resolve(reader).create_lockfile(tmp_path / "project.lock")
    original = dataset.records[-1].ref
    newer = publish(
        registry.publisher,
        FIXTURE_RECIPE,
        PackageInput(original.without_revision(), payload={"new": True}),
        dependencies=(dataset.records[0].ref,),
        seed=True,
    )
    assert newer.ref != original
    reader = registry.reader()
    with patch.object(reader._client, "run", wraps=reader._client.run) as commands:
        graph = dataset.resolve(reader, lockfile=lock)
    dataset.check(graph)
    assert len(commands.call_args_list) == 1
    assert "--update" not in commands.call_args.args


def test_full_install_budget(registry: Registry) -> None:
    dataset = registry.dataset("shared", 8, "mixed")
    reader = registry.reader()
    with (
        patch.object(reader._client, "run", wraps=reader._client.run) as commands,
        patch.object(Session, "send", autospec=True, side_effect=Session.send) as requests,
        patch.object(Git, "clone", autospec=True, side_effect=Git.clone) as clones,
    ):
        graph = dataset.resolve(reader, install=True)
    assert [call.args[0] for call in commands.call_args_list] == ["install"]
    assert clones.call_count == sum(record.has_source for record in graph.records)
    archives = Counter(
        call.args[1].url
        for call in requests.call_args_list
        if call.args[1].method == "GET" and "conan_package.tgz" in call.args[1].url
    )
    assert archives and max(archives.values()) == 1
    check_files(graph.records)


def test_snapshot_queries_do_not_perform_io(registry: Registry) -> None:
    graph = registry.dataset("shared", 32).resolve(registry.reader())
    with (
        patch.object(graph.catalog._client, "run", side_effect=AssertionError("Conan I/O")),
        patch.object(Session, "send", side_effect=AssertionError("Network I/O")),
        patch.object(StoredRecipe, "__init__", side_effect=AssertionError("Recipe I/O")),
    ):
        assert len(graph.dependencies()) == 32
        assert all(graph.info(record.ref) is record for record in graph.records)
