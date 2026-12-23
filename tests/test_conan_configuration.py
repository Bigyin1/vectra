"""The SDK consumes Conan configuration prepared by the caller."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol, cast
from unittest.mock import patch

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish, registry_refs
from tests.graph_helpers import Graph
from tests.helpers import local_record, write_rtl_recipe
from vectra._internal.conan.lockfile import create_lockfile
from vectra._internal.errors import CatalogError
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Record, Ref
from vectra._internal.packages.workspace import Workspace
from vectra._internal.publication import PackageInput
from vectra.testing.configuration import configured_home


class _Profile(Protocol):
    settings: Mapping[str, str]


def test_clean_conan_home_needs_profiles_only_for_dependency_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CONAN_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    catalog = Catalog()
    home = tmp_path / ".conan2"
    assert catalog._client.home == home
    ref = Ref("ip.consumer/1.0")
    recipe = write_rtl_recipe(tmp_path / "project", ref)
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    workspace.init()
    workspace.add(recipe.parent)
    assert workspace.members == {ref: recipe.parent}
    assert catalog.read_recipe(recipe)._package_ref == ref

    lock = recipe.with_name("conan.lock")
    lock.write_bytes(b"previous lock contents\n")
    with pytest.raises(CatalogError, match="Could not create the dependency lockfile") as caught:
        create_lockfile(catalog._client, recipe)
    assert f"default build profile '{home / 'profiles/default'}' doesn't exist" in str(caught.value)
    assert "conan profile detect" in str(caught.value)
    assert lock.read_bytes() == b"previous lock contents\n"
    assert not (home / "profiles/default").exists()


def test_profile_environment_overrides_global_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = configured_home(tmp_path / "home")
    default = home / "profiles/default"
    content = default.read_text()
    default.unlink()
    (home / "profiles/host").write_text(content.replace("Release", "Debug"))
    (home / "profiles/build").write_text(content)
    (home / "global.conf").write_text(
        "core:default_profile=missing-host\ncore:default_build_profile=missing-build\n"
    )
    monkeypatch.setenv("CONAN_DEFAULT_PROFILE", "host")
    monkeypatch.setenv("CONAN_DEFAULT_BUILD_PROFILE", "build")
    profiles = cast(Mapping[str, _Profile], Catalog(home)._client.run("profile", "show"))
    assert profiles["host"].settings["build_type"] == "Debug"
    assert profiles["build"].settings["build_type"] == "Release"
    assert not default.exists()


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (None, r"default host profile '.*profiles/project-host' doesn't exist"),
        ("include(missing-profile)\n", r"Profile not found: missing-profile"),
        ("[settings]\nos=NotAnOS\n", r"Invalid setting 'NotAnOS'"),
    ],
)
def test_profile_errors_identify_the_selected_host_profile(
    tmp_path: Path, content: str | None, message: str
) -> None:
    home = configured_home(tmp_path / "home")
    (home / "global.conf").write_text("core:default_profile=project-host\n")
    if content is not None:
        (home / "profiles/project-host").write_text(content)
    recipe = write_rtl_recipe(tmp_path / "project", Ref("ip.consumer/1.0"))
    with pytest.raises(CatalogError, match=message) as caught:
        Catalog(home)._client.graph(recipe)
    assert type(caught.value) is CatalogError


def test_unknown_explicit_remote_is_named_in_lock_error(tmp_path: Path) -> None:
    home = configured_home(tmp_path / "home")
    recipe = write_rtl_recipe(tmp_path / "project", Ref("ip.consumer/1.0"))
    with pytest.raises(CatalogError, match=r"Remote 'unknown'.*disabled"):
        create_lockfile(Catalog(home, remote="unknown")._client, recipe)
    assert not recipe.with_name("conan.lock").exists()


def test_native_command_reports_a_regular_python_exception(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "home"))
    native_error = RuntimeError("Invalid query expression")
    with (
        patch("conan.api.subapi.command.CommandAPI.run", side_effect=native_error),
        pytest.raises(
            CatalogError, match="Could not run Conan profile: Invalid query expression"
        ) as caught,
    ):
        catalog._client.run("profile", "show")
    assert caught.value.__cause__ is native_error


def test_missing_cached_recipe_reports_the_requirement_and_its_consumer(tmp_path: Path) -> None:
    home = configured_home(tmp_path / "home")
    recipe = write_rtl_recipe(
        tmp_path / "project",
        Ref("ip.consumer/1.0"),
        '    requires = ("ip.missing/1.0",)\n',
    )
    with pytest.raises(CatalogError, match=r"ip.missing/1.0.*Required by 'ip.consumer/1.0'"):
        Catalog(home)._client.graph(recipe)


def test_malformed_conanrc_is_reported_as_a_catalog_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".conanrc").write_text("invalid line\n")
    with pytest.raises(CatalogError, match=r"initialize the Conan client home") as caught:
        Catalog()
    assert isinstance(caught.value.__cause__, ValueError)


def test_explicit_conan_home_must_be_a_directory(tmp_path: Path) -> None:
    home = tmp_path / "file"
    home.write_text("user data\n")
    with pytest.raises(CatalogError, match=r"initialize the Conan client home.*file"):
        Catalog(home)
    assert home.read_text() == "user data\n"


def test_configured_profile_defaults_are_used_without_rewriting(*, catalog: Catalog) -> None:
    home = catalog._client.home
    default = home / "profiles/default"
    content = default.read_text()
    default.unlink()
    (home / "profiles/project-host").write_text(content.replace("Release", "Debug"))
    (home / "profiles/project-build").write_text(content)
    config = home / "global.conf"
    config.write_text(
        "core:default_profile=project-host\ncore:default_build_profile=project-build\n"
    )
    before = {path.name: path.read_bytes() for path in (home / "profiles").iterdir()}
    catalog = Catalog(str(home))
    profiles = cast(Mapping[str, _Profile], catalog._client.run("profile", "show"))
    assert profiles["host"].settings["build_type"] == "Debug"
    assert profiles["build"].settings["build_type"] == "Release"
    root = Record(Ref.from_fields("soc", "cpu", "rtl", None, "1.0"))
    assert Graph(catalog, local_record(root)).records == ()
    root = publish(catalog, FIXTURE_RECIPE, local_record(root))
    assert before == {path.name: path.read_bytes() for path in (home / "profiles").iterdir()}
    assert config.read_text() == (
        "core:default_profile=project-host\ncore:default_build_profile=project-build\n"
    )
    assert not (home / "vectra-profile").exists()
    assert not (home / "vectra-build-profile").exists()


def test_unconfigured_profile_is_reported_by_conan(tmp_path: Path, *, catalog: Catalog) -> None:
    home = configured_home(tmp_path / "cache")
    (home / "profiles/default").unlink()
    catalog = Catalog(home)
    with pytest.raises(CatalogError, match="profile"):
        Graph(
            catalog,
            local_record(Record(Ref.from_fields("soc", "cpu", "rtl", None, "1.0"))),
        )
    assert not (home / "profiles/default").exists()


def test_multiple_enabled_remotes_require_an_explicit_selection(tmp_path: Path) -> None:
    home = configured_home(tmp_path / "cache")
    connection = Catalog(home)
    connection._client.run("remote", "add", "first", "http://127.0.0.1:1")
    connection._client.run("remote", "add", "second", "http://127.0.0.1:2")
    with pytest.raises(CatalogError, match="Multiple enabled registry remotes"):
        Catalog(home)
    selected = Catalog(home, remote="second")
    assert selected._client.remote == "second"


def test_publish_without_remote_fails_before_preparing_inputs(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "offline"))
    payload = {"test": True}
    record = PackageInput(Ref.from_fields("soc", "top", "rtl", None, "1.0"), payload)
    with patch.object(
        catalog._client, "run", side_effect=AssertionError("Unexpected Conan command")
    ):
        with pytest.raises(CatalogError, match="requires a configured registry remote"):
            publish(catalog, FIXTURE_RECIPE, record)
        with pytest.raises(CatalogError, match="requires a configured registry remote"):
            catalog._client.upload(str(record.ref))
    assert registry_refs(catalog) == ()
    assert tuple(sorted(Graph(catalog, record).edges)) == ()
