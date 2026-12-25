"""Coordinates are portable values; operation context belongs to catalogs and graphs."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish, registry_refs
from tests.graph_helpers import Graph
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
from vectra._internal.publication import PackageInput
from vectra.testing import local_server


@pytest.fixture
def other_catalog(tmp_path: Path) -> Iterator[Catalog]:
    with local_server(tmp_path / "other-server") as server:
        yield Catalog(server.configure(tmp_path / "other-home"))


def test_one_reference_can_be_used_with_distinct_catalogs(
    catalog: Catalog, other_catalog: Catalog
) -> None:
    ref = Ref("soc.cpu.rtl/1.0")
    first = publish(
        catalog, FIXTURE_RECIPE, PackageInput(ref, {"origin": "first"}, pkg_types=("fixture",))
    )
    second = publish(
        other_catalog,
        FIXTURE_RECIPE,
        PackageInput(ref, {"origin": "second"}, pkg_types=("fixture",)),
    )
    assert catalog.published_recipe(ref).record.payload == {"origin": "first"}
    assert other_catalog.get(ref).payload == {"origin": "second"}
    assert Graph(catalog, ref).record.ref == first.ref
    assert Graph(other_catalog, ref).record.ref == second.ref
    assert registry_refs(catalog)[0] == first.ref
    assert registry_refs(other_catalog) == (second.ref,)
    assert ref == Ref(str(ref)) and hash(ref) == hash(Ref(str(ref)))
