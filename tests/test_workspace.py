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
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, InvalidPackage
from vectra.api.records import Record, Ref
from vectra.api.runtime import Context, Result
from vectra.api.workspace import Workspace

pytestmark = pytest.mark.conan_remote


@pytest.fixture
def rtl(catalog: Catalog, checkout: Path, git_origin: Path) -> Record:
    assert git_origin.is_dir()
    path = checkout / "conanfile.py"
    git_commit(checkout, {path.name: rtl_recipe(Ref("soc.cpu/1.0"))}, push=True)
    return catalog.prepare(locked_recipe(catalog, path, commit=True)).publish()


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
    chosen = publish(catalog, FIXTURE_RECIPE, PackageInput(dependency))
    path = checkout / "conanfile.py"
    declaration = f"    requires = ({str(dependency)!r},)\n"
    git_commit(checkout, {path.name: rtl_recipe(Ref("soc.cpu/1.0"), declaration)}, push=True)
    cpu = catalog.prepare(locked_recipe(catalog, path, commit=True)).publish()
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    workspace.open(cpu.ref)
    publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("shared.stdlib/1.3")))
    monkeypatch.chdir(workspace.path.parent)
    graph = Graph(catalog, cpu.ref.without_revision())
    assert graph.requirements == (chosen.ref,)


def test_native_discovery_supplies_working_sources_instead_of_cached_sources(
    catalog: Catalog, rtl: Record, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cached = catalog.get(rtl.ref, with_sources=True)
    assert not cached.is_editable and cached.source is not None
    assert cached.source.is_relative_to(catalog._client.cache_directory)
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    source = workspace.open(rtl.ref)
    monkeypatch.chdir(workspace.path.parent)
    graph = Graph(catalog, rtl.ref.without_revision())
    installed = graph.get(with_sources=True)[0]
    assert installed.is_editable and installed.source == source
    assert not installed.source.is_relative_to(catalog._client.cache_directory)
    assert catalog.get(rtl.ref, with_sources=True).source == source
    output = json.loads(json.dumps(installed.to_dict()))
    assert output["is_editable"] is True and output["source"] == str(source)
    with pytest.raises(AttributeError):
        installed.is_editable = False  # type: ignore[misc]
    (source / "cpu.sv").write_text("working version")
    ready_source = graph.get()[0].source
    assert ready_source is not None and (ready_source / "cpu.sv").read_text() == "working version"
    workspace.remove(source)
    assert (source / "conanfile.py").is_file()
    assert not catalog.get(rtl.ref, with_sources=True).is_editable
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
        PackageInput(Ref("soc.parent/1.0"), source=checkout),
        dependencies=(rtl.ref,),
    )
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    source = workspace.open(rtl.ref)
    monkeypatch.chdir(workspace.path.parent)
    graph = Graph(catalog, parent.ref)
    with patch.object(catalog._client, "run", wraps=catalog._client.run) as commands:
        selected = graph.get((rtl.ref.without_revision(),), with_sources=True)
        assert len(selected) == 1 and selected[0].source == source
        assert selected[0].is_editable
        assert not commands.call_args_list
        ready = graph.get(with_sources=True)
        assert not any(call.args[0] == "install" for call in commands.call_args_list)
    assert len(ready) == 2 and sum(record.is_editable for record in ready) == 1
    with patch.object(catalog._client, "run", side_effect=AssertionError("Conan I/O")):
        assert graph.get(with_sources=True) == ready


def test_editable_artifact_paths_can_exist_only_after_local_build(
    catalog: Catalog,
    checkout: Path,
    git_origin: Path,
    tmp_path: Path,
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert git_origin.is_dir()
    artifact = tmp_path / "original.lib"
    artifact.write_text("published library")
    ref = Ref("soc.cpu/1.0")
    path = checkout / "conanfile.py"
    declaration = "    artifacts = {'timing/cpu.lib': 'artifacts/timing/cpu.lib'}\n"
    git_commit(checkout, {path.name: rtl_recipe(ref, declaration)}, push=True)
    execution = catalog.prepare(locked_recipe(catalog, path, commit=True), expected=Context)
    record = execution.publish(Result({"timing/cpu.lib": artifact}))
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    source = workspace.open(record.ref)
    monkeypatch.chdir(workspace.path.parent)
    graph = Graph(catalog, record.ref)
    editable = graph.get()[0]
    path = source / "artifacts/timing/cpu.lib"
    assert editable.is_editable and editable.files == {"timing/cpu.lib": path}
    assert not path.exists()
    assert graph.get(with_sources=True)[0].source == source
    path.parent.mkdir(parents=True)
    path.write_text("locally built library")
    assert graph.get()[0].files["timing/cpu.lib"].read_text() == "locally built library"


def test_workspace_consumer_can_save_and_reuse_native_lockfile(
    catalog: Catalog, rtl: Record, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    source = workspace.open(rtl.ref)
    monkeypatch.chdir(workspace.path.parent)
    local = PackageInput(Ref("soc.top/1.0"))
    graph = Graph(catalog, local, dependencies=(rtl.ref.without_revision(),))
    lock = graph.create_lockfile(tmp_path / "project.lock")
    locked = Graph(catalog, local, dependencies=(rtl.ref.without_revision(),), lockfile=lock)
    assert locked.get(with_sources=True)[0].source == source
    assert tuple(sorted(locked.edges)) == tuple(sorted(graph.edges))


def test_open_without_repository_source_is_rejected(catalog: Catalog, tmp_path: Path) -> None:
    record = publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("soc.meta.data.default/1.0")))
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


def test_a_cached_snapshot_does_not_silently_switch_to_new_editables(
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
        PackageInput(Ref("soc.parent/1.0"), source=checkout),
        dependencies=(rtl.ref,),
    )
    snapshot = Graph(catalog, parent.ref)
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    source = workspace.open(rtl.ref)
    monkeypatch.chdir(workspace.path.parent)
    cached = snapshot.get((rtl.ref,), with_sources=True)[0]
    assert not cached.is_editable and cached.ref == rtl.ref
    assert cached.source is not None and cached.source != source
    ready = Graph(catalog, parent.ref).get((rtl.ref.without_revision(),), with_sources=True)
    assert ready[0].is_editable and ready[0].source == source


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


def test_editable_dependency_exposes_only_its_runtime_graph(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = Workspace(catalog, tmp_path / "conanws.yml")
    for name in ("alpha", "zulu", "demo--layout", "demo--chip"):
        directory = tmp_path / name
        directory.mkdir()
        path = directory / "conanfile.py"
        path.write_text(f"""from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Package

class Recipe(PackageRecipe):
    name = "{name}"
    version = "1.0"

    @classmethod
    def resolve_inputs(cls):
        if cls.name == "demo--chip":
            yield Input("demo--layout/1.0", Package, "build")
        if cls.name == "demo--layout":
            yield Input("zulu/1.0", Package, "runtime")
            yield Input("alpha/1.0", Package, "runtime")
            yield Input("unavailable/1.0", Package, "build")
            yield Input("editor/1.0", Package, "dev")
""")
        if name != "demo--chip":
            workspace.add(directory)

    monkeypatch.chdir(tmp_path / "demo--chip")
    recipe = locked_recipe(catalog, Path.cwd() / "conanfile.py")
    ctx = catalog.prepare(recipe, dev=True).context
    assert tuple(ctx.build_inputs) == ("demo--layout",)
    with pytest.raises(InvalidPackage, match="Editable package"):
        ctx.build_dependencies(ctx.build_inputs["demo--layout"])
    assert not ctx.dev_inputs
    ordered = [p.ref.package_name for p in ctx.build_inputs.topological()]
    assert ordered[-1] == "demo--layout" and set(ordered[:-1]) == {"zulu", "alpha"}
    assert tuple(catalog.context(Ref("demo--layout/1.0")).dependencies) == ("zulu", "alpha")
    lock = recipe.lockfile.read_text()
    assert "unavailable" not in lock and "editor" not in lock
