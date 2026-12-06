"""Coordinate-only queries keep ordinary callers independent of revision selection."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from vectra._internal.publication import PackageInput, publish
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.query import SearchQuery
from vectra.api.records import Ref
from vectra.testing import LocalServer
from vectra.testing.catalog import FIXTURE_RECIPE


def test_search_refs_reads_only_the_index_and_defaults_to_one_revision(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path
) -> None:
    logical = Ref("soc.cpu.rtl.default/1.0")
    first = publish(catalog, FIXTURE_RECIPE, PackageInput(logical, {"generation": 1}))
    second = publish(catalog, FIXTURE_RECIPE, PackageInput(logical, {"generation": 2}))
    library = publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("soc.cpu/1.0")))
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    with (
        patch.object(reader._client, "download_recipe", side_effect=AssertionError("Metadata")),
        patch.object(reader._client, "run", wraps=reader._client.run) as commands,
    ):
        refs = reader._search_refs(SearchQuery())
        assert refs == (library.ref, second.ref)
        assert [call.args[0] for call in commands.call_args_list] == ["list"]
        assert reader._search_refs(SearchQuery(), all_revisions=True) == tuple(
            sorted((first.ref, second.ref, library.ref))
        )
        assert reader._search_refs(SearchQuery(team="rtl")) == (second.ref,)
        assert reader._search_refs(SearchQuery(revision=first.ref.revision)) == (first.ref,)
        assert reader._search_refs(SearchQuery(component="absent")) == ()
        commands.reset_mock()
        with pytest.raises(InvalidPackage):
            SearchQuery(component="cpu*")
        commands.assert_not_called()
    assert reader._search_refs(SearchQuery()) == tuple(
        record.ref for record in reader.search(SearchQuery())
    )
