"""Metadata reads do not fetch binaries; installed records expose verified paths."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml  # type: ignore[import-untyped]

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish, registry_refs
from tests.graph_helpers import Graph
from vectra._internal.conan.types import NativeGraph
from vectra._internal.errors import Conflict, InvalidPackage
from vectra._internal.packages.artifacts import Artifacts
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import JSON, Record, Ref
from vectra._internal.publication import PackageInput
from vectra.testing import LocalServer


def test_metadata_operations_leave_artifacts_on_the_server(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path
) -> None:
    artifact = tmp_path / "cpu.lib"
    artifact.write_bytes(b"package data" * 10000)
    leaf = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref("soc.cpu.be.lib-lef/1.0"), files={"cpu.lib": artifact}, pkg_types=("fixture",)
        ),
    )
    parent = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref("soc.parent.rtl/1.0"), pkg_types=("fixture",)),
        dependencies=(leaf.ref,),
    )
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    ref = Ref.from_fields(**leaf.ref.to_dict())
    with patch.object(reader._client, "run", wraps=reader._client.run) as commands:
        metadata = reader.published_recipe(ref).record
        assert type(metadata) is Record and metadata.file_names == ("cpu.lib",)
        assert not metadata.files and metadata.source is None
        assert registry_refs(reader) == tuple(sorted((leaf.ref, parent.ref)))
        assert Graph(reader, Ref.from_fields(**parent.ref.to_dict())).dependencies() == (metadata,)
        graph = Graph(
            reader,
            PackageInput(Ref("soc.top.rtl/1.0"), pkg_types=("fixture",)),
            dependencies=(parent.ref,),
        )
        assert metadata in graph.records
        assert not any(path.is_dir() for path in reader._client.home.rglob("artifacts"))
        assert not any(call.args[0] == "install" for call in commands.call_args_list)
        ready = reader.get(ref)
        assert ready.binary_ref == leaf.binary_ref
        assert ready.files["cpu.lib"].read_bytes() == artifact.read_bytes()
        assert sum(call.args[0] == "install" for call in commands.call_args_list) == 1
        assert type(next(item for item in graph.records if item.ref == ref)) is Record


@pytest.mark.parametrize(
    "contents",
    [b"", b"contents that belong only to the package", b"x" * (2 * 1024 * 1024 + 1)],
    ids=["empty", "small", "multiple-chunks"],
)
def test_native_binary_identity_and_immutable_recipe_revision(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path, contents: bytes
) -> None:
    artifact = tmp_path / "artifact.bin"
    artifact.write_bytes(contents)
    ref = Ref("soc.cpu.be.lib-lef/1.0")
    first = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(ref, files={"result.bin": artifact}, pkg_types=("fixture",)),
    )
    folder = catalog.published_recipe(first.ref).directory
    metadata = yaml.safe_load((folder / "conandata.yml").read_text())["vectra"]
    assert metadata == {"files": ["result.bin"], "payload": None, "pkg_types": ["fixture"]}
    assert not (folder / "record.json").exists()
    assert not (folder / "artifacts").exists()
    assert first.binary_ref is not None
    assert first.binary_ref.startswith(f"{first.ref}:")
    assert catalog.get_binary(first.binary_ref).files["result.bin"].read_bytes() == contents
    relocated = tmp_path / "another.bin"
    relocated.write_bytes(artifact.read_bytes())
    assert (
        publish(
            catalog,
            FIXTURE_RECIPE,
            PackageInput(ref, files={"result.bin": relocated}, pkg_types=("fixture",)),
        ).binary_ref
        == first.binary_ref
    )
    relocated.write_bytes(b"new contents")
    with pytest.raises(Conflict, match="different release is already published"):
        publish(
            catalog,
            FIXTURE_RECIPE,
            PackageInput(ref, files={"result.bin": relocated}, pkg_types=("fixture",)),
        )
    assert catalog.get(first.ref).binary_ref == first.binary_ref
    assert catalog.get(first.ref).files["result.bin"].read_bytes() == contents
    second = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref("soc.cpu.be.lib-lef/2.0"),
            {"generation": 2},
            files={"result.bin": relocated},
            pkg_types=("fixture",),
        ),
    )
    assert first.ref != second.ref
    assert catalog.get(first.ref).files["result.bin"].read_bytes() == artifact.read_bytes()
    assert second.files["result.bin"].read_bytes() == b"new contents"
    reader = Catalog(conan_server.configure(tmp_path / "cold-reader"))
    assert reader.get_binary(first.binary_ref).files["result.bin"].read_bytes() == contents


def test_source_presence_and_source_readiness_are_distinct(
    catalog: Catalog, checkout: Path
) -> None:
    record = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref("soc.cpu.rtl/1.0"), source=checkout, pkg_types=("fixture",)),
    )
    metadata = catalog.published_recipe(record.ref).record
    assert type(metadata) is Record and metadata.has_source
    assert record.has_source and record.source is None
    fetched = catalog.get(record.ref, with_sources=True)
    assert fetched.has_source and fetched.source is not None
    assert (fetched.source / "cpu.sv").is_file()
    empty = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref("soc.empty.be.lib-lef/1.0"), pkg_types=("fixture",)),
    )
    assert not empty.has_source and empty.source is None
    output = json.loads(json.dumps(fetched.to_dict()))
    assert output["source"] == str(fetched.source)


def test_missing_package_file_is_not_reported_as_installed(
    catalog: Catalog, tmp_path: Path
) -> None:
    artifact = tmp_path / "file"
    artifact.write_text("contents")
    record = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref("soc.cpu.be.lib-lef/1.0"), files={"file": artifact}, pkg_types=("fixture",)
        ),
    )
    record.files["file"].unlink()
    assert catalog.published_recipe(record.ref).record.file_names == ("file",)
    with pytest.raises(InvalidPackage, match="missing a declared file") as caught:
        catalog.get(record.ref)
    assert str(record.ref) in str(caught.value)
    assert str(record.files["file"]) in str(caught.value)


@pytest.mark.parametrize(
    "attribute", ["ref", "payload", "file_names", "has_source", "files", "source"]
)
def test_metadata_and_installed_fields_are_read_only(attribute: str) -> None:
    metadata = Record(Ref("soc.cpu.rtl/1.0"), {"value": [1]}, pkg_types=("fixture",))
    ready = metadata.with_contents()
    if attribute in ("ref", "payload", "file_names", "has_source"):
        with pytest.raises(AttributeError):
            setattr(metadata, attribute, None)
    with pytest.raises(AttributeError):
        setattr(ready, attribute, None)
    assert ready == metadata


def test_installed_record_requires_the_declared_contents() -> None:
    ref = Ref("soc.cpu.be.lib-lef/1.0")
    with pytest.raises(ValueError, match="declared file names"):
        Record(ref, artifacts=Artifacts(("missing",)), pkg_types=("fixture",)).with_contents()
    with pytest.raises(ValueError, match="no SCM source"):
        Record(ref, pkg_types=("fixture",)).with_contents(source=Path("/source"))


def test_installation_reuses_the_immutable_payload() -> None:
    payload: JSON = {"nested": [1, 2]}
    metadata = Record(Ref("soc.cpu.rtl/1.0"), payload, pkg_types=("fixture",))
    ready = metadata.with_contents()
    assert ready.payload is metadata.payload


def test_incomplete_package_is_rejected_before_upload(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = tmp_path / "result"
    artifact.write_text("contents")
    export = catalog._client.export_package

    def incomplete(
        path: Path, *, lockfile: Path | None = None, output: Path | None = None
    ) -> NativeGraph:
        native = export(path, lockfile=lockfile, output=output)
        folder = native.root.conanfile.package_folder
        assert folder is not None
        (Path(folder) / "artifacts/result").unlink()
        return native

    monkeypatch.setattr(catalog._client, "export_package", incomplete)
    with patch.object(catalog._client, "upload", wraps=catalog._client.upload) as upload:
        with pytest.raises(InvalidPackage, match="missing a declared file"):
            publish(
                catalog,
                FIXTURE_RECIPE,
                PackageInput(
                    Ref("soc.cpu.be.lib-lef/1.0"),
                    files={"result": artifact},
                    pkg_types=("fixture",),
                ),
            )
        upload.assert_not_called()
    assert registry_refs(catalog) == ()
