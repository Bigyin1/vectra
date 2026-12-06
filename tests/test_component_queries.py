"""Representation queries preserve component identity, with independent versions and revisions."""

from __future__ import annotations

from vectra._internal.publication import PackageInput, publish
from vectra.api.catalog import Catalog
from vectra.api.query import SearchQuery
from vectra.api.records import Ref
from vectra.testing.catalog import FIXTURE_RECIPE


def test_component_query_does_not_inherit_rtl_version_or_revision(
    catalog: Catalog,
) -> None:
    rtl = Ref.from_fields(
        "soc",
        "cpu",
        "rtl",
        "default",
        "1.0",
        revision="a" * 32,
    )
    be = publish(
        catalog, FIXTURE_RECIPE, PackageInput(Ref.from_fields("soc", "cpu", "be", "lib-lef", "4.0"))
    )
    publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("other", "cpu", "be", "lib-lef", "4.0")),
    )
    query = SearchQuery.for_component(rtl, team="be", type="lib-lef")
    assert query.version is None and query.revision is None
    assert catalog.search(query) == (be,)
    exact = SearchQuery.for_component(
        rtl, team="be", type="lib-lef", version="4.0", revision=be.ref.revision
    )
    assert catalog.search(exact) == (be,)
    assert catalog._search_refs(query) == (be.ref,)
