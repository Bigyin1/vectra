"""Conan failures keep their SDK types and actionable diagnostics."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.internal.errors import NotFoundException  # type: ignore[import-untyped]

from vectra._internal.errors import CatalogError, InvalidPackage, NotFound
from vectra._internal.packages.catalog import Catalog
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


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (AssertionError(), "AssertionError"),
        (ConanException("Connection lost"), "Connection lost"),
        (NotFoundException("Unavailable"), "Unavailable"),
    ],
)
def test_install_reports_unattributed_requests_without_guessing(
    tmp_path: Path, failure: Exception, reason: str
) -> None:
    catalog = Catalog(configured_home(tmp_path / "home"))
    refs = ("demo.cpu/1.0#abcd", "demo.bus/2.0#def0")
    with (
        patch.object(catalog._client, "_execute", side_effect=failure),
        pytest.raises(CatalogError) as caught,
    ):
        catalog._client.install(requires=refs)
    message = str(caught.value)
    assert reason in message
    assert f"Requested packages: {', '.join(refs)}" in message
    assert "demo.other" not in message
    assert caught.value.__cause__ is failure


def test_install_identifies_a_single_request_and_redacts_credentials(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "home"))
    failure = ConanException("Cannot connect to https://user:example-secret@example.test/conan")
    ref = "demo.cpu/1.0#abcd"
    with (
        patch.object(catalog._client, "_execute", side_effect=failure),
        pytest.raises(CatalogError) as caught,
    ):
        catalog._client.install(requires=(ref,))
    assert f"Requested packages: {ref}" in str(caught.value)
    assert "https://***@example.test/conan" in str(caught.value)
    assert "example-secret" not in str(caught.value)


@pytest.mark.parametrize(
    "arguments",
    [
        ("graph", "info", "--requires", "demo.cpu/1.0#abcd"),
        ("download", "demo.cpu/1.0#abcd"),
        ("upload", "demo.cpu/1.0#abcd"),
        ("cache", "path", "demo.cpu/1.0#abcd"),
        ("export-pkg", "/project/conanfile.py"),
        ("install", "/project/conanfile.py"),
        ("lock", "create", "/project/conanfile.py"),
        ("workspace", "add", "/project"),
    ],
)
def test_empty_command_errors_keep_operation_context(
    tmp_path: Path, arguments: tuple[str, ...]
) -> None:
    catalog = Catalog(configured_home(tmp_path / "home"))
    with (
        patch.object(catalog._client, "_execute", side_effect=AssertionError()),
        pytest.raises(CatalogError) as caught,
    ):
        catalog._client.run(*arguments)
    assert arguments[-1] in str(caught.value)
    assert "AssertionError" in str(caught.value)


def test_empty_native_error_exposes_its_cause(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "home"))
    failure = ConanException()
    failure.__cause__ = OSError("Remote unavailable")
    with (
        patch.object(catalog._client, "_execute", side_effect=failure),
        pytest.raises(CatalogError, match="Remote unavailable"),
    ):
        catalog._client.run("install", "--requires", "demo.cpu/1.0")
