"""Name, version, kind and namespace participate in catalog search."""

from __future__ import annotations

import pytest

from tests.helpers import local_record
from vectra._internal.publication import publish
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.query import SearchQuery
from vectra.api.records import Record, Ref
from vectra.testing.catalog import FIXTURE_RECIPE


def test_payload_cannot_override_identity(catalog: Catalog) -> None:
    record = Record(
        Ref.from_fields("demo", "source", "release", "default", "1.0"),
        {"name": "wrong", "version": "wrong", "kind": "payload-kind", "namespace": "payload-ns"},
    )
    record = publish(catalog, FIXTURE_RECIPE, local_record(record))
    assert catalog.search(SearchQuery(component="source", version="1.0")) == (record,)
    assert not catalog.search(SearchQuery(component="wrong"))
    assert catalog.search(SearchQuery(team="release")) == (record,)
    assert not catalog.search(SearchQuery(team="payload-kind"))
    assert catalog.search(SearchQuery(namespace="demo")) == (record,)
    assert not catalog.search(SearchQuery(namespace="payload-ns"))


def test_team_and_type_are_independent_identity_and_search_fields(catalog: Catalog) -> None:
    rtl = publish(
        catalog,
        FIXTURE_RECIPE,
        local_record(Record(Ref.from_fields("soc", "cpu", "rtl", "default", "1.0"))),
    )
    alternate = publish(
        catalog,
        FIXTURE_RECIPE,
        local_record(Record(Ref.from_fields("soc", "cpu", "rtl", "gate", "1.0"))),
    )
    be = publish(
        catalog,
        FIXTURE_RECIPE,
        local_record(Record(Ref.from_fields("soc", "cpu", "be", "lib-lef", "1.0"))),
    )
    assert len({rtl.ref, alternate.ref, be.ref}) == 3
    assert str(rtl.ref.without_revision()) == "soc.cpu.rtl.default/1.0"
    assert str(be.ref.without_revision()) == "soc.cpu.be.lib-lef/1.0"
    assert catalog.search(SearchQuery(team="rtl")) == (rtl, alternate)
    assert catalog.search(SearchQuery(type="gate")) == (alternate,)
    assert catalog.search(SearchQuery(team="be", type="lib-lef")) == (be,)
    assert catalog.search(SearchQuery(team="rtl", type="lib-lef")) == ()


@pytest.mark.parametrize(
    "query, pattern",
    [
        (SearchQuery(), "*.*/*#*"),
        (
            SearchQuery(namespace="soc", component="cpu", team="be", type="lib-lef"),
            "soc.cpu.be.lib-lef/*#*",
        ),
        (SearchQuery(version="1.0"), "*.*/1.0#*"),
    ],
)
def test_pattern_preserves_exact_filters(query: SearchQuery, pattern: str) -> None:
    assert query._conan_pattern(all_revisions=True) == pattern


@pytest.mark.parametrize(
    "field,value",
    [
        ("namespace", ""),
        ("namespace", "with/slash"),
        ("team", "RTL"),
        ("team", ""),
        ("component", "cpu*"),
        ("component", "' OR true //"),
        ("type", "?"),
        ("version", "[>=1.0]"),
        ("version", "V1"),
        ("revision", "*"),
    ],
)
def test_invalid_search_fields_raise_domain_errors(field: str, value: str) -> None:
    with pytest.raises(InvalidPackage, match=field):
        SearchQuery(**{field: value})
