"""Whole-tree operations use a fixed graph, with dependency-first default retrieval."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from tests.graph_helpers import Graph
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.records import Ref


@pytest.mark.parametrize("published", [False, True])
def test_default_retrieval_batches_the_tree_and_preserves_snapshot(
    catalog: Catalog, checkout: Path, tmp_path: Path, *, published: bool
) -> None:
    artifact = tmp_path / "report"
    artifact.write_text("original")
    leaf = publish(
        catalog, FIXTURE_RECIPE, PackageInput(Ref("soc.z-leaf.rtl.default/1.0"), source=checkout)
    )
    root = PackageInput(
        Ref("soc.a-root.rtl.default/1.0"),
        source=checkout,
        files={"report": artifact},
    )
    stored = publish(catalog, FIXTURE_RECIPE, root, dependencies=(leaf.ref.without_revision(),))
    graph = (
        Graph(catalog, root.ref)
        if published
        else Graph(catalog, root, dependencies=(leaf.ref.without_revision(),))
    )
    artifact.write_text("later")
    publish(catalog, FIXTURE_RECIPE, root, dependencies=(leaf.ref,), seed=True)
    with patch.object(catalog._client, "run", wraps=catalog._client.run) as commands:
        assert graph.get(()) == graph.get((), with_sources=True) == ()
        commands.assert_not_called()
        ready = graph.get(with_sources=True)
        expected = (leaf.ref, stored.ref) if published else (leaf.ref,)
        assert tuple(record.ref for record in ready) == expected
        assert all(record.source and (record.source / "cpu.sv").is_file() for record in ready)
        if published:
            assert ready[-1].files["report"].read_text() == "original"
        assert graph.get() == ready
        assert graph.get(with_sources=True) == ready
        assert graph.get((leaf.ref.without_revision(),))[0] is ready[0]
        assert [call.args[0] for call in commands.call_args_list] == ["install"]


def test_empty_local_graph_defaults_do_not_run_conan(catalog: Catalog) -> None:
    graph = Graph(catalog, PackageInput(Ref("soc.empty.rtl.default/1.0")))
    with patch.object(catalog._client, "run", side_effect=AssertionError("Unexpected I/O")):
        assert graph.dependencies() == ()
        assert graph.get() == graph.get(with_sources=True) == ()
