"""Downstream workflows need consumers, editable projects and incremental updates."""

from pathlib import Path
from unittest.mock import patch

import pytest
from dulwich.objects import Commit
from dulwich.repo import Repo

from tests.helpers import write_rtl_recipe
from vectra._internal.dependency_graph import Graph
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError
from vectra.api.records import LocalRecord
from vectra.testing import (
    FixtureFile,
    LocalServer,
    Sandbox,
    configured_home,
    git_commit,
    git_repository,
)
from vectra.testing.catalog import FIXTURE_RECIPE

pytestmark = pytest.mark.conan_remote


def test_existing_source_incremental_publish_and_executable_update(
    conan_server: LocalServer,
    tmp_path: Path,
) -> None:
    env = Sandbox(conan_server, tmp_path / "fixtures", namespace="flow")
    util = env.publish(env.package(env.ref("util")))
    initial = env.package(env.ref("cpu"), sources={"run.sh": FixtureFile("first", 0o755)})
    assert initial.source is not None
    record = env.package(env.ref("cpu"), source=initial.source)
    first = env.publish(record, dependencies=(util.ref,))
    git_commit(
        initial.source,
        {"run.sh": FixtureFile("second", 0o755)},
        push=True,
        author="Flow <flow@example.invalid>",
    )
    second = env.publish(record, dependencies=(util.ref,))
    assert first.ref != second.ref
    reader = env.new_catalog()
    for published, content in ((first, "first"), (second, "second")):
        installed = reader.get_with_sources(published.ref)
        assert installed.source is not None
        assert (installed.source / "run.sh").read_text() == content
        assert (installed.source / "run.sh").stat().st_mode & 0o111
    with Repo(initial.source) as repo:
        commit = repo[repo.head()]
        assert isinstance(commit, Commit)
        assert commit.author == b"Flow <flow@example.invalid>"


def test_package_sets_accept_previously_published_refs(
    conan_server: LocalServer,
    tmp_path: Path,
) -> None:
    env = Sandbox(conan_server, tmp_path)
    util = env.publish(env.package(env.ref("util")))
    records = {name: env.package(env.ref(name)) for name in ("cpu", "top")}
    result = env.publish_set(records, dependencies={"cpu": (util.ref,), "top": ("cpu",)})
    graph = Graph(
        env.new_catalog(), LocalRecord(env.ref("consumer")), dependencies=(result["top"].ref,)
    )
    assert {r.ref.component for r in graph.records} == {
        "consumer",
        "top",
        "cpu",
        "util",
    }


def test_consumer_recipe_lock_and_workspace_next_to_project(
    conan_server: LocalServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = Sandbox(conan_server, tmp_path / "fixtures")
    catalog = env.catalog
    cpu = env.package(env.ref("cpu"), sources={"cpu.sv": "RTL"})
    published = catalog.publish(FIXTURE_RECIPE, cpu)
    requirements = f"    requires_packages = ({str(published.ref.without_revision())!r},)\n"
    path = write_rtl_recipe(tmp_path / "project", env.ref("top"), requirements)
    project = catalog.read_recipe(path)
    assert project._resolve(catalog).get_with_sources()[0].source != cpu.source
    project._resolve(catalog).create_lockfile()
    assert project.lockfile.is_file()
    project.lockfile.unlink()
    workspace = env.workspace(directory=tmp_path)
    assert cpu.source is not None
    write_rtl_recipe(cpu.source, cpu.ref)
    workspace.add(cpu.source)
    monkeypatch.chdir(path.parent)
    editable = project._resolve(catalog).get_with_sources()[0]
    assert editable.source == cpu.source and editable.is_editable


def test_git_init_existing_directory_and_explicit_reuse(tmp_path: Path) -> None:
    directory = tmp_path / "checkout"
    directory.mkdir()
    (directory / "existing").write_text("preserve")
    git_repository(directory, {"cpu.sv": "first"})
    with Repo(directory) as repo:
        first = repo.head()
    git_repository(directory, {"cpu.sv": "second"}, reuse=True)
    with Repo(directory) as repo:
        commit = repo[repo.head()]
        assert isinstance(commit, Commit)
        assert commit.parents == [first]
    assert (directory / "existing").read_text() == "preserve"


def test_local_server_defaults_allow_local_git_sources(
    conan_server: LocalServer,
    tmp_path: Path,
) -> None:
    env = Sandbox(conan_server, tmp_path / "fixtures")
    catalog = Catalog(conan_server.configure(tmp_path / "client"))
    published = catalog.publish(
        FIXTURE_RECIPE, env.package(env.ref("cpu"), sources={"cpu.sv": "RTL"})
    )
    assert catalog.get_with_sources(published.ref).source is not None


def test_profile_uses_native_detection_and_preserves_existing_profile(tmp_path: Path) -> None:
    with patch(
        "conan.internal.api.profile.detect.detect_defaults_settings",
        return_value=[
            ("os", "Linux"),
            ("arch", "armv8"),
            ("build_type", "Release"),
        ],
    ) as detect:
        home = configured_home(tmp_path / "client")
        assert "arch=armv8" in (home / "profiles/default").read_text()
        (home / "profiles/default").write_text("custom profile")
        configured_home(home)
        assert (home / "profiles/default").read_text() == "custom profile"
        assert detect.call_count == 1


def test_fixture_ref_coordinates_and_invalid_source_options(
    conan_server: LocalServer,
    tmp_path: Path,
) -> None:
    env = Sandbox(conan_server, tmp_path, namespace="soc")
    assert (
        str(env.ref("cpu_core", "2.0", team="be", type="lib-lef")) == "soc.cpu_core.be.lib-lef/2.0"
    )
    with pytest.raises(ValueError, match="existing directory"):
        env.package(env.ref("cpu"), source=tmp_path, sources={})
    with pytest.raises(FileNotFoundError):
        env.package(env.ref("cpu"), source=tmp_path / "missing")


def test_single_publication_keeps_lock_choice_and_records_only_successes(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "fixtures")
    catalog = env.catalog
    dependency = env.package(env.ref("cpu"))
    first = env.publish(dependency)
    consumer = LocalRecord(env.ref("top"))
    declarations = (dependency.ref,)
    lock = Graph(catalog, consumer, dependencies=declarations).create_lockfile(
        tmp_path / "conan.lock"
    )
    dependency.payload = {"generation": 2}
    second = env.publish(dependency)
    assert first.ref != second.ref
    locked = env.publish(consumer, dependencies=declarations, lockfile=lock)
    reader = env.new_catalog()
    assert Graph(reader, consumer, dependencies=declarations, lockfile=lock).requirements == (
        first.ref,
    )
    assert Graph(reader, locked.ref).requirements == (second.ref,)
    with pytest.raises(CatalogError):
        env.publish(env.package(env.ref("broken")), dependencies=(env.ref("absent"),))
    assert str(first.ref) in env.diagnostics() and str(second.ref) in env.diagnostics()
    assert "Published: test.broken." not in env.diagnostics()
