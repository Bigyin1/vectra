"""Snapshot queries neither fetch packages nor observe newer remote revisions."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from tests.graph_helpers import Graph
from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
from vectra._internal.publication import PackageInput


def test_metadata_access_reads_the_captured_diamond_without_io(catalog: Catalog) -> None:
    leaf = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc", "leaf", "rtl", None, "1.0")),
    )
    parent = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc", "parent", "rtl", None, "1.0")),
        dependencies=(leaf.ref,),
    )
    local = PackageInput(Ref.from_fields("soc", "top", "rtl", None, "1.0"), {"root": True})
    graph = Graph(catalog, local, dependencies=(parent.ref, leaf.ref))
    newer = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(leaf.ref.without_revision(), {"generation": 2}),
        seed=True,
    )
    with patch.object(
        catalog._client, "run", side_effect=AssertionError("Metadata must not call Conan")
    ):
        assert graph.info(leaf.ref.without_revision()) is graph.info(leaf.ref)
        assert graph.info(leaf.ref).payload is None
        assert graph.dependencies(parent.ref.without_revision()) == (leaf,)
        assert graph.dependencies() == (leaf, parent)
        assert graph.dependencies(leaf.ref) == ()
        for operation in (graph.info, graph.dependencies):
            with pytest.raises(InvalidPackage, match="Revision"):
                operation(newer.ref)
            with pytest.raises(InvalidPackage, match="Unknown reference"):
                operation(Ref.from_fields("soc", "absent", "rtl", None, "1.0"))
        assert graph.root_ref == local.ref
        with pytest.raises(InvalidPackage, match="Unknown reference"):
            graph.info(local.ref)
