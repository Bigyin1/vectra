"""The standard YAML format is an optional adapter over LocalRecord and Graph."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, Conflict, InvalidPackage, NotFound
from vectra.api.records import LocalRecord, Record, Ref
from vectra.api.workspace import Workspace
from vectra.tools.manifest import ManifestFile


@pytest.fixture
def file_catalog(tmp_path: Path) -> Catalog:
    return Catalog(tmp_path / "file-home")


def test_yaml_paths_payload_and_explicit_dependency_edits(tmp_path: Path) -> None:
    path = tmp_path / "project/manifest.yml"
    path.parent.mkdir()
    path.write_text(
        "ref: soc.top.rtl.default/1.0\n"
        "files: {spec.json: build/spec.json}\npayload: {sources: [top.sv]}\n"
        "dependencies: [soc.cpu.rtl.default/1.0#old]\n"
    )
    document = ManifestFile(path)
    assert document.record.source == path.parent
    assert document.record.files == {"spec.json": path.parent / "build/spec.json"}
    record = document.record
    assert isinstance(record.payload, dict)
    record.payload["sources"] = []
    assert document.record is record and document.record.payload == {"sources": []}
    document.add(Ref("soc.cpu.rtl.default/2.0#new"))
    document.add(Ref("soc.cpu.rtl.default/2.0#new"))
    assert document.dependencies == (Ref("soc.cpu.rtl.default/2.0#new"),)
    assert "1.0#old" in path.read_text()
    document.save()
    restored = ManifestFile(path)
    assert restored.dependencies == document.dependencies
    assert restored.record.payload == document.record.payload
    with pytest.raises(Conflict):
        restored.remove(Ref("soc.cpu.rtl.default/2.0#other"))
    with pytest.raises(NotFound):
        restored.remove(Ref("soc.unknown.rtl.default/1.0"))
    with pytest.raises(InvalidPackage, match="itself"):
        restored.add(restored.record.ref)
    restored.remove(Ref("soc.cpu.rtl.default/2.0"))
    restored.save()
    assert ManifestFile(path).dependencies == ()
    assert restored.lockfile == path.parent / "manifest.lock"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[]",
        "ref: [",
        "ref: no-ref",
        "ref: soc.top.rtl.default/1.0#fixed",
        "ref: soc.top.rtl.default/1.0\nunknown: true",
        "ref: soc.top.rtl.default/1.0\ndependencies: [42]",
        "ref: soc.top.rtl.default/1.0\ndependencies: [broken]",
        "ref: soc.top.rtl.default/1.0\ndependencies: ['shared.stdlib/[>=1 <2]']",
        "ref: soc.top.rtl.default/1.0\nfiles: [file.bin]",
        "ref: soc.top.rtl.default/1.0\npayload: {when: 2020-01-01}",
        "!!python/object/apply:builtins.print [unsafe]",
        "ref: soc.top.rtl.default/1.0\n"
        "dependencies: [soc.cpu.rtl.default/1.0, soc.cpu.rtl.default/1.0]",
        "ref: soc.top.rtl.default/1.0\n"
        "dependencies: [soc.cpu.rtl.default/1.0, soc.cpu.rtl.default/2.0]",
        "ref: soc.top.rtl.default/1.0\ndependencies: [soc.top.rtl.default/1.0]",
    ],
)
def test_invalid_yaml_is_rejected_without_remote_access(
    file_catalog: Catalog, tmp_path: Path, text: str
) -> None:
    path = tmp_path / "manifest.yml"
    path.write_text(text)
    with (
        patch.object(file_catalog._client, "run", side_effect=AssertionError("Unexpected command")),
        pytest.raises(InvalidPackage),
    ):
        ManifestFile(path)
    assert path.read_text() == text


def test_create_preserves_existing_files_and_supports_independent_manifests(tmp_path: Path) -> None:
    ref = Ref("demo.block.analysis.model/1.0")
    first = ManifestFile.create(ref, tmp_path / "config/model.yaml")
    second = ManifestFile.create(ref, tmp_path / "config/report.yml")
    assert first.record.source == first.path.parent
    assert second.record.source == second.path.parent
    assert first.lockfile != second.lockfile
    original = first.path.read_bytes()
    with pytest.raises(Conflict, match="already exists"):
        ManifestFile.create(ref, first.path)
    assert first.path.read_bytes() == original
    with pytest.raises(InvalidPackage, match="revision"):
        ManifestFile.create(Ref(f"{ref}#fixed"), tmp_path / "bad.yaml")
    assert not (tmp_path / "bad.yaml").exists()


@pytest.fixture
def scm_package(catalog: Catalog, checkout: Path, git_origin: Path) -> Record:
    assert git_origin.is_dir()
    return catalog.publish(LocalRecord(Ref("soc.cpu.rtl.default/1.0"), source=checkout))


@pytest.mark.conan_remote
def test_full_tree_is_batched_and_lock_refresh_is_explicit(
    catalog: Catalog, scm_package: Record, tmp_path: Path
) -> None:
    artifact = tmp_path / "leaf.bin"
    artifact.write_text("leaf bytes")
    leaf = catalog.publish(
        LocalRecord(Ref("soc.leaf.data.default/1.0"), files={"leaf.bin": artifact})
    )
    parent = catalog.publish(
        LocalRecord(Ref("soc.parent.rtl.default/1.0")),
        dependencies=(scm_package.ref, leaf.ref),
    )
    document = ManifestFile.create(
        Ref("soc.top.rtl.default/1.0"), tmp_path / "project/manifest.yml"
    )
    document.add(parent.ref.without_revision())
    document.save()
    document.create_lockfile(catalog)
    original = document.lockfile.read_bytes()
    catalog.publish(LocalRecord(parent.ref.without_revision(), {"new": True}))
    graph = document._resolve(catalog)
    assert graph.info(parent.ref.without_revision()).ref == parent.ref
    with patch.object(catalog._client, "run", wraps=catalog._client.run) as commands:
        installed = graph.get_with_sources()
        assert sum(call.args[0] == "install" for call in commands.call_args_list) == 1
    assert len(installed) == 3
    assert (
        next(r for r in installed if r.ref == leaf.ref).files["leaf.bin"].read_text()
        == "leaf bytes"
    )
    assert next(r for r in installed if r.ref == scm_package.ref).source is not None
    assert document.lockfile.read_bytes() == original
    document.create_lockfile(catalog)
    assert document.lockfile.read_bytes() != original
    assert document._resolve(catalog).info(parent.ref.without_revision()).ref != parent.ref


@pytest.mark.conan_remote
def test_failed_lock_refresh_preserves_previous_file(catalog: Catalog, tmp_path: Path) -> None:
    document = ManifestFile.create(Ref("soc.top.rtl.default/1.0"), tmp_path / "manifest.yml")
    document.create_lockfile(catalog)
    original = document.lockfile.read_bytes()
    document.add(Ref("soc.absent.rtl.default/1.0"))
    document.save()
    with pytest.raises(CatalogError):
        document.create_lockfile(catalog)
    assert document.lockfile.read_bytes() == original


@pytest.mark.conan_remote
def test_yaml_graph_uses_native_workspace_from_current_directory(
    catalog: Catalog, scm_package: Record, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = ManifestFile.create(
        Ref("soc.top.rtl.default/1.0"), tmp_path / "project/manifest.yml"
    )
    document.add(scm_package.ref)
    document.save()
    source = Workspace(catalog, document.path.parent / "conanws.yml").open(scm_package.ref)
    monkeypatch.chdir(document.path.parent)
    graph = document._resolve(catalog)
    editable = graph.get_with_sources()[0]
    assert editable.is_editable and editable.source == source
    with patch.object(catalog._client, "run", side_effect=AssertionError("Unexpected install")):
        assert graph.get_with_sources() == (editable,)


@pytest.mark.parametrize("name", ["input.lock", "input.json", "input"])
def test_invalid_extension_never_creates_or_overwrites_a_manifest(
    tmp_path: Path, name: str
) -> None:
    path = tmp_path / name
    ref = Ref("soc.top.rtl.default/1.0")
    with pytest.raises(InvalidPackage, match="extension"):
        ManifestFile.create(ref, path)
    assert not path.exists()
    path.write_text(f"ref: {ref}\n")
    with pytest.raises(InvalidPackage, match="extension"):
        ManifestFile(path)
    assert path.read_text() == f"ref: {ref}\n"


@pytest.mark.parametrize("link", ["symlink", "hardlink"])
def test_lockfile_alias_to_manifest_is_rejected_before_conan(
    file_catalog: Catalog, tmp_path: Path, link: str
) -> None:
    document = ManifestFile.create(Ref("soc.top.rtl.default/1.0"), tmp_path / "manifest.yml")
    original = document.path.read_bytes()
    path = document.lockfile
    if link == "symlink":
        path.symlink_to(document.path)
    else:
        path.hardlink_to(document.path)
    with (
        patch.object(file_catalog._client, "run", side_effect=AssertionError("Unexpected Conan")),
        pytest.raises(InvalidPackage, match="different files"),
    ):
        document.create_lockfile(file_catalog)
    assert document.path.read_bytes() == original
    with pytest.raises(InvalidPackage, match="different files"):
        ManifestFile(document.path)


def test_yaml_duplicate_keys_use_standard_loader_behavior(tmp_path: Path) -> None:
    path = tmp_path / "manifest.yml"
    path.write_text(
        "ref: soc.top.rtl.default/1.0\n"
        "dependencies: [soc.first.rtl.default/1.0]\n"
        "dependencies: [soc.second.rtl.default/1.0]\n"
        "payload: {value: 1, value: 2}\n"
    )
    document = ManifestFile(path)
    assert document.dependencies == (Ref("soc.second.rtl.default/1.0"),)
    assert document.record.payload == {"value": 2}


@pytest.mark.parametrize("source", [".", "rtl", "true", "null"])
def test_source_is_not_a_manifest_field(tmp_path: Path, source: str) -> None:
    path = tmp_path / "manifest.yml"
    path.write_text(f"ref: soc.cpu.rtl.default/1.0\nsource: {source}\n")
    with pytest.raises(InvalidPackage, match="source"):
        ManifestFile(path)


@pytest.mark.parametrize("team", ["rtl", "be"])
def test_manifest_defaults_to_project_sources_with_an_explicit_scm_opt_out(
    tmp_path: Path,
    team: str,
) -> None:
    manifest = ManifestFile.create(
        Ref(f"soc.cpu.{team}.default/1.0"), tmp_path / team / "manifest.yml"
    )
    record = manifest.record
    assert record.source == manifest.path.parent
    record.source = None
    assert manifest.record is record and manifest.record.source is None
    manifest.save()
    assert "source:" not in manifest.path.read_text()


def test_default_name_and_lockfile_are_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    manifest = ManifestFile.create(Ref("soc.cpu.rtl.default/1.0"))
    assert manifest.path == tmp_path / "manifest.yml"
    assert manifest.lockfile == tmp_path / "manifest.lock"
    assert ManifestFile().record.ref == manifest.record.ref


@pytest.mark.conan_remote
@pytest.mark.parametrize("update", [False, True])
def test_resolve_preserves_explicit_scm_in_snapshot_and_publication(
    catalog: Catalog, checkout: Path, git_origin: Path, tmp_path: Path, *, update: bool
) -> None:
    assert git_origin.is_dir()
    document = ManifestFile.create(
        Ref("soc.top.rtl.default/1.0"), tmp_path / "project/manifest.yml"
    )
    document.record.payload = {"generation": 1}
    document.save()
    document.create_lockfile(catalog)
    manifest_before = document.path.read_bytes()
    lock_before = document.lockfile.read_bytes()
    document.record.source = checkout
    graph = document._resolve(catalog, update=update)
    local = graph.record
    assert isinstance(local, LocalRecord) and local.source == checkout
    assert document.record is local
    document.record.payload = {"generation": 2}
    published = graph._publish()
    assert published.has_source and published.payload == {"generation": 2}
    installed = catalog.get_with_sources(published.ref)
    assert installed.source is not None and installed.source != checkout
    assert (installed.source / "cpu.sv").read_bytes() == (checkout / "cpu.sv").read_bytes()
    assert document.path.read_bytes() == manifest_before
    assert document.lockfile.read_bytes() == lock_before


def test_manifest_editing_and_record_creation_need_no_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "unused-conan-home"
    monkeypatch.setenv("CONAN_HOME", str(home))
    with (
        patch("vectra._internal.client.ConanAPI", side_effect=AssertionError("Conan initialized")),
        patch("requests.sessions.Session.send", side_effect=AssertionError("Network")),
    ):
        manifest = ManifestFile.create(Ref("soc.top.rtl.default/1.0"), tmp_path / "manifest.yml")
        manifest.add(Ref("soc.cpu.rtl.default/1.0"))
        manifest.record.files = {"result": tmp_path / "build/result"}
        manifest.record.payload = {"nested": {"value": 1}}
        manifest.save()
        restored = ManifestFile(manifest.path)
        record = restored.record
        record.source = tmp_path / "repository"
        assert restored.record is record
        assert isinstance(record.payload, dict)
        record.payload["nested"] = {}
        record.files.clear()
        assert restored.record.payload == {"nested": {}}
        assert restored.record.files == {}
        assert ManifestFile(restored.path).record.payload == {"nested": {"value": 1}}
        restored.remove(restored.dependencies[0])
        restored.save()
        assert ManifestFile(restored.path).dependencies == ()
    assert not home.exists()


def test_manifest_preserves_declared_stage_on_save(tmp_path: Path) -> None:
    path = tmp_path / "manifest.yml"
    path.write_text("ref: demo.cpu/1.0\nstage: rtl\n")
    ManifestFile(path).save()
    assert ManifestFile(path).stage == "rtl"
