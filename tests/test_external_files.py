"""Read embedded and shared artifacts through one catalog interface."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish, registry_refs
from tests.graph_helpers import Graph
from tests.operation_trace import trace_operations
from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
from vectra._internal.publication import PackageInput
from vectra.testing import LocalServer

pytestmark = pytest.mark.conan_remote


def test_external_only_package_needs_neither_mount_nor_binary_archive(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path
) -> None:
    shared_path = tmp_path / "unmounted" / "cpu.gds"
    files = {"gds": shared_path}
    published = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref("soc.cpu.be.result/1.0"),
            files=files,
            external_names=frozenset(files),
            pkg_types=("fixture",),
        ),
    )
    reader = Catalog(conan_server.configure(tmp_path / "reader"))

    with trace_operations() as trace:
        metadata = reader.published_recipe(published.ref).record
        result = reader.get(published.ref)

    assert not shared_path.exists()
    assert metadata.files == {} and metadata.file_names == ("gds",)
    assert result.file_names == published.file_names == ("gds",)
    assert result.files == published.files == files
    assert result.to_dict()["files"] == {"gds": str(shared_path)}
    assert "external_files" not in result.to_dict()
    assert trace.recipe_downloads == 1
    assert trace.installs == trace.package_downloads == 0


@pytest.mark.parametrize("lookup", ["catalog", "graph"])
def test_mixed_package_resolves_both_paths_and_installs_only_embedded_files(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path, lookup: str
) -> None:
    report = tmp_path / "run.log"
    report.write_text("backend log")
    layout = tmp_path / "cpu.gds"
    layout.write_bytes(b"shared GDS")
    published = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref("soc.cpu.be.result/1.0"),
            payload={"stage": "route"},
            files={"run.log": report, "gds": layout},
            external_names=frozenset({"gds"}),
            pkg_types=("fixture",),
        ),
    )
    recipe_folder = catalog.published_recipe(published.ref).directory
    exported = yaml.safe_load((recipe_folder / "conandata.yml").read_text())["vectra"]
    assert exported["payload"] == {"stage": "route"}
    assert exported["external_files"] == {"gds": str(layout)}
    assert exported["files"] == ["run.log"]
    layout.unlink()
    reader = Catalog(conan_server.configure(tmp_path / "reader"))

    with trace_operations() as trace:
        if lookup == "graph":
            result = Graph(reader, published.ref, install=True).record
        else:
            result = reader.get(published.ref)

    assert result.file_names == ("gds", "run.log")
    assert set(result.files) == {"gds", "run.log"}
    assert result.files["gds"] == layout
    assert result.files["run.log"].read_text() == "backend log"
    assert trace.installs == trace.package_downloads == 1


def test_external_path_changes_require_a_new_version(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path
) -> None:
    ref = Ref("soc.cpu.be.result/1.0")
    previous_path = tmp_path / "shared" / "old" / "cpu.gds"
    current_path = tmp_path / "shared" / "new" / "cpu.gds"
    external_names = frozenset({"gds"})
    previous = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            ref, files={"gds": previous_path}, external_names=external_names, pkg_types=("fixture",)
        ),
    )
    current = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref("soc.cpu.be.result/2.0"),
            files={"gds": current_path},
            external_names=external_names,
            pkg_types=("fixture",),
        ),
    )
    assert previous.ref.revision is not None
    assert current.ref.revision is not None
    assert previous.ref != current.ref

    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    assert reader.get(previous.ref).files == {"gds": previous_path}
    assert reader.get(current.ref).files == {"gds": current_path}


@pytest.mark.parametrize(
    ("invalid", "message"),
    [
        ("relative", "requires an absolute path"),
        ("undeclared", "refer to undeclared files"),
    ],
)
def test_invalid_external_file_metadata_is_rejected_before_publication(
    catalog: Catalog, tmp_path: Path, invalid: str, message: str
) -> None:
    artifact = tmp_path / "cpu.gds"
    artifact.write_bytes(b"packaged GDS")
    path = Path("cpu.gds") if invalid == "relative" else artifact
    record = PackageInput(
        Ref("soc.cpu.be.result/1.0"),
        files={"gds": path},
        external_names=frozenset({"gds" if invalid == "relative" else "other"}),
        pkg_types=("fixture",),
    )

    with pytest.raises(InvalidPackage, match=message):
        publish(catalog, FIXTURE_RECIPE, record)

    assert registry_refs(catalog) == ()
