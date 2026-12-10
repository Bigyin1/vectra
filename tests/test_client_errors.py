"""Conan failures keep their SDK types and actionable diagnostics."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.internal.errors import NotFoundException  # type: ignore[import-untyped]

from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, InvalidPackage, NotFound
from vectra.testing.configuration import configured_home


@pytest.mark.parametrize(
    ("operation", "native_error", "kind", "expected"),
    [
        (
            "graph",
            ConanException("Profile not found"),
            CatalogError,
            "Could not resolve dependencies",
        ),
        (
            "lock",
            ConanException("profile settings invalid"),
            CatalogError,
            "create the dependency lockfile",
        ),
        ("install", ConanException("missing binary"), CatalogError, "retrieve package contents"),
        ("workspace", ConanException("invalid conanws.yml"), CatalogError, "update the workspace"),
        (
            "download",
            NotFoundException("Recipe not found"),
            NotFound,
            "A required package is unavailable",
        ),
        (
            "graph",
            ConanException("backend not in lockfile"),
            InvalidPackage,
            "absent from its lockfile",
        ),
    ],
)
def test_command_errors_show_backend_text_and_keep_cause(
    *,
    tmp_path: Path,
    operation: str,
    native_error: Exception,
    kind: type[CatalogError],
    expected: str,
) -> None:
    catalog = Catalog(configured_home(tmp_path / "home"))
    with (
        patch.object(catalog._client, "_execute", side_effect=native_error),
        pytest.raises(kind, match=expected) as caught,
    ):
        catalog._client.run(operation)
    assert type(caught.value) is kind
    assert str(native_error) in str(caught.value)
    assert caught.value.__cause__ is native_error


def test_credential_in_error_url_does_not_reach_the_display_message(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "home"))
    native = ConanException("Cannot connect to https://user:example-secret@example.test/conan")
    with (
        patch.object(catalog._client, "_execute", side_effect=native),
        pytest.raises(CatalogError, match=r"https://\*\*\*@example\.test/conan") as caught,
    ):
        catalog._client.run("graph")
    assert "example-secret" not in str(caught.value)
    assert caught.value.__cause__ is native
