"""Native workspaces select working copies without SDK sidecars or path overlays."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_git import git_commit
from tests.fixture_publication import publish
from tests.graph_helpers import Graph
from tests.helpers import locked_recipe, rtl_recipe
from vectra._internal.errors import CatalogError, InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Record, Ref
from vectra._internal.packages.workspace import Workspace
from vectra._internal.publication import PackageInput

pytestmark = pytest.mark.conan_remote


@pytest.fixture
def rtl(catalog: Catalog, checkout: Path, git_origin: Path) -> Record:
    assert git_origin.is_dir()
    path = checkout / "conanfile.py"
    git_commit(checkout, {path.name: rtl_recipe(Ref("soc.cpu.rtl/1.0"))}, push=True)
    return catalog.publish(locked_recipe(catalog, path, commit=True))


def test_open_reuses_repository_recipe_and_preserves_work(
    catalog: Catalog, rtl: Record, tmp_path: Path
) -> None:
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    source = workspace.open(rtl.ref)
    assert workspace.members == {rtl.ref.without_revision(): source}
    assert (source / "conanfile.py").is_file()
    assert not (source / "record.json").exists()
    assert not (source / "conandata.yml").exists()
    text = (source / "conanfile.py").read_text()
    assert "vectra_local" not in text and "vectra_revision" not in text
    (source / "cpu.sv").write_text("local edits")
    stamp = (source / "conanfile.py").stat().st_mtime_ns
    with patch(
        "vectra._internal.conan.workspace.open_sources", side_effect=AssertionError("Clone")
    ):
        assert workspace.open(rtl.ref) == source
    assert (source / "cpu.sv").read_text() == "local edits"
    assert (source / "conanfile.py").stat().st_mtime_ns == stamp


def test_open_keeps_declared_exact_version_in_editable_recipe(
    catalog: Catalog,
    checkout: Path,
    git_origin: Path,
    tmp_path: Path,
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert git_origin.is_dir()
    dependency = Ref("shared.stdlib/1.2")
    chosen = publish(catalog, FIXTURE_RECIPE, PackageInput(dependency, pkg_types=("fixture",)))
    path = checkout / "conanfile.py"
    declaration = f"    requires = ({str(dependency)!r},)\n"
    git_commit(checkout, {path.name: rtl_recipe(Ref("soc.cpu.rtl/1.0"), declaration)}, push=True)
    cpu = catalog.publish(locked_recipe(catalog, path, commit=True))
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    workspace.open(cpu.ref)
    publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("shared.stdlib/1.3"), pkg_types=("fixture",)))
    monkeypatch.chdir(workspace.path.parent)
    graph = Graph(catalog, cpu.ref.without_revision())
    assert graph.requirements == (chosen.ref,)


def test_native_discovery_supplies_working_sources_instead_of_cached_sources(
    catalog: Catalog, rtl: Record, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cached = catalog.get_with_sources(rtl.ref)
    assert not cached.is_editable and cached.source is not None
    assert cached.source.is_relative_to(catalog._client.cache_directory)
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    source = workspace.open(rtl.ref)
    monkeypatch.chdir(workspace.path.parent)
    graph = Graph(catalog, rtl.ref.without_revision())
    installed = graph.records[0]
    assert installed.is_editable and installed.source == source
    assert not installed.source.is_relative_to(catalog._client.cache_directory)
    assert catalog.get_with_sources(rtl.ref).source == source
    output = json.loads(json.dumps(installed.to_dict()))
    assert output["is_editable"] is True and output["source"] == str(source)
    with pytest.raises(AttributeError):
        installed.is_editable = False  # type: ignore[misc]
    (source / "cpu.sv").write_text("working version")
    ready_source = graph.records[0].source
    assert ready_source is not None and (ready_source / "cpu.sv").read_text() == "working version"
    workspace.remove(source)
    assert (source / "conanfile.py").is_file()
    assert not catalog.get_with_sources(rtl.ref).is_editable
    workspace.add(source)
    assert catalog.get(rtl.ref).is_editable


def test_mixed_graph_batches_cached_and_editable_packages(
    *,
    catalog: Catalog,
    rtl: Record,
    checkout: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref("soc.parent.rtl/1.0"), source=checkout, pkg_types=("fixture",)),
        dependencies=(rtl.ref,),
    )
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    source = workspace.open(rtl.ref)
    monkeypatch.chdir(workspace.path.parent)
    with patch.object(catalog._client, "run", wraps=catalog._client.run) as commands:
        graph = Graph(catalog, parent.ref, install=True)
        assert [call.args[0] for call in commands.call_args_list] == ["install"]
    assert len(graph.records) == 2
    editable = graph.info(rtl.ref.without_revision())
    assert editable.is_editable and editable.source == source
    assert not graph.record.is_editable


def test_editable_artifact_paths_can_exist_only_after_local_build(
    catalog: Catalog,
    checkout: Path,
    git_origin: Path,
    tmp_path: Path,
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert git_origin.is_dir()
    ref = Ref("soc.cpu.be.lib-lef/1.0")
    path = checkout / "conanfile.py"
    declaration = "    outputs = {'timing': 'artifacts/timing/cpu.lib'}\n"
    git_commit(
        checkout, {path.name: rtl_recipe(ref, declaration), ".gitignore": "artifacts/\n"}, push=True
    )
    recipe = locked_recipe(catalog, path, commit=True)
    artifact = checkout / "artifacts/timing/cpu.lib"
    artifact.parent.mkdir(parents=True)
    artifact.write_text("published library")
    record = catalog.publish(recipe)
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    source = workspace.open(record.ref)
    monkeypatch.chdir(workspace.path.parent)
    graph = Graph(catalog, record.ref)
    editable = graph.records[0]
    path = source / "artifacts/timing/cpu.lib"
    assert editable.is_editable and editable.files == {"artifacts/timing/cpu.lib": path}
    assert not path.exists()
    assert graph.records[0].source == source
    path.parent.mkdir(parents=True)
    path.write_text("locally built library")
    assert graph.records[0].files["artifacts/timing/cpu.lib"].read_text() == "locally built library"


def test_workspace_consumer_can_save_and_reuse_native_lockfile(
    catalog: Catalog, rtl: Record, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    source = workspace.open(rtl.ref)
    monkeypatch.chdir(workspace.path.parent)
    local = PackageInput(Ref("soc.top.rtl/1.0"), pkg_types=("fixture",))
    graph = Graph(catalog, local, dependencies=(rtl.ref.without_revision(),))
    lock = graph.create_lockfile(tmp_path / "project.lock")
    locked = Graph(catalog, local, dependencies=(rtl.ref.without_revision(),), lockfile=lock)
    assert locked.records[0].source == source
    assert tuple(sorted(locked.edges)) == tuple(sorted(graph.edges))


def test_open_without_repository_source_is_rejected(catalog: Catalog, tmp_path: Path) -> None:
    record = publish(
        catalog, FIXTURE_RECIPE, PackageInput(Ref("soc.meta.data/1.0"), pkg_types=("fixture",))
    )
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    with pytest.raises(InvalidPackage, match="no repository source"):
        workspace.open(record.ref)
    assert not workspace.path.exists()


def test_failed_clone_exposes_sdk_error_and_preserves_original_cause(
    catalog: Catalog, rtl: Record, git_origin: Path, tmp_path: Path
) -> None:
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    git_origin.rename(tmp_path / "offline.git")
    with pytest.raises(CatalogError, match="Could not obtain repository sources") as error:
        workspace.open(rtl.ref)
    assert error.value.__cause__ is not None
    assert "does not exist" in str(error.value)
    assert str(git_origin) in str(error.value)
    assert not workspace.path.exists()


def test_malformed_workspace_is_reported_as_catalog_error(catalog: Catalog, tmp_path: Path) -> None:
    path = tmp_path / "conanws.yml"
    path.write_text("packages: [\n")
    with pytest.raises(CatalogError, match="Could not read the workspace"):
        _ = Workspace(catalog, path).members
    with pytest.raises(InvalidPackage, match=r"conanws\.yml"):
        Workspace(catalog, tmp_path / "workspace.yaml")


def test_open_does_not_adopt_an_unrelated_existing_directory(
    catalog: Catalog, rtl: Record, tmp_path: Path
) -> None:
    source = tmp_path / "existing"
    source.mkdir()
    (source / "user.txt").write_text("keep me")
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    with pytest.raises(CatalogError, match="Could not obtain repository sources"):
        workspace.open(rtl.ref, directory=source)
    assert (source / "user.txt").read_text() == "keep me"
    assert not (source / "conanfile.py").exists()
    assert not workspace.path.exists()
