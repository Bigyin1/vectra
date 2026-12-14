"""Batch installation uses the resolved snapshot and fetches only requested sources."""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from pathlib import Path

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import export_recipe, publish
from tests.graph_helpers import Graph
from tests.native_recipes import LocalRecipe
from vectra._internal.conan.types import NativeGraph
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, Conflict, InvalidPackage
from vectra.api.records import Record, Ref


def test_sources_and_files_are_fetched_once_without_project_lockfile(
    catalog: Catalog,
    checkout: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    capsys: pytest.CaptureFixture[str],
) -> None:
    leaf = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref.from_fields("soc", "leaf", "rtl", "default", "1.0"),
            source=checkout,
        ),
    )
    artifact = tmp_path / "report.txt"
    artifact.write_text("report")
    parent = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref.from_fields("soc", "parent", "rtl", "default", "1.0"),
            source=checkout,
            files={"report": artifact},
        ),
        dependencies=(leaf.ref,),
    )
    graph = Graph(
        catalog,
        PackageInput(Ref.from_fields("soc", "top", "rtl", "default", "1.0")),
        dependencies=(parent.ref,),
    )
    graph.create_lockfile(tmp_path / "project.lock").unlink()
    artifact.unlink()
    calls: list[tuple[str, ...]] = []
    run = catalog._client.run

    def track(*arguments: str) -> object:
        calls.append(arguments)
        return run(*arguments)

    monkeypatch.setattr(catalog._client, "run", track)
    fetched = graph.get_with_sources((parent.ref, leaf.ref, parent.ref))
    assert tuple(record.ref for record in fetched) == (parent.ref, leaf.ref)
    assert fetched[0].files["report"].read_text() == "report"
    assert all(
        record.source is not None and (record.source / "cpu.sv").is_file() for record in fetched
    )
    assert graph.get_with_sources((leaf.ref,))[0] is fetched[1]
    assert graph.get_with_sources(()) == ()
    assert all(
        record.source is None and not record.files
        for record in graph.records
        if isinstance(record, Record)
    )
    assert "vectra-" not in capsys.readouterr().err
    assert len(calls) == 1 and calls[0][0] == "install"
    assert calls[0].count("--requires") == 2 and "--output-folder" not in calls[0]
    assert not Path(calls[0][calls[0].index("--lockfile") + 1]).exists()


def test_metadata_only_selection_does_not_run_conan(
    catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc", "meta", "be", "default", "1.0")),
    )
    graph = Graph(
        catalog,
        PackageInput(Ref.from_fields("soc", "top", "rtl", "default", "1.0")),
        dependencies=(record.ref,),
    )

    def reject(*_arguments: str) -> object:
        raise AssertionError("Metadata and invalid selections must not invoke Conan")

    monkeypatch.setattr(catalog._client, "run", reject)
    assert graph.get_with_sources((record.ref,)) == (record,)
    assert graph.get_with_sources(()) == ()
    for ref in (
        graph.root_ref,
        Ref.from_fields("soc", "absent", "rtl", "default", "1.0"),
    ):
        with pytest.raises(InvalidPackage, match=r"published dependencies|Unknown reference"):
            graph.get_with_sources((ref,))


def test_failed_batch_can_be_retried(
    catalog: Catalog, checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dependency = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc", "cpu", "rtl", "default", "1.0"), source=checkout),
    )
    graph = Graph(
        catalog,
        PackageInput(Ref.from_fields("soc", "top", "rtl", "default", "1.0")),
        dependencies=(dependency.ref,),
    )

    def fail(
        _requires: tuple[str, ...], _sources: Mapping[str, bool], **_kwargs: Path
    ) -> NativeGraph:
        raise CatalogError("temporary failure")

    with monkeypatch.context() as patch:
        patch.setattr(catalog._client, "install", fail)
        with pytest.raises(CatalogError, match="temporary failure"):
            graph.get_with_sources((dependency.ref,))
    assert graph.get_with_sources((dependency.ref,))[0].source is not None


def test_install_must_match_the_resolved_references(
    catalog: Catalog, checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requested = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc", "cpu", "rtl", "default", "1.0"), source=checkout),
    )
    unexpected = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc", "other", "rtl", "default", "1.0")),
    )
    root = PackageInput(Ref.from_fields("soc", "top", "rtl", "default", "1.0"))
    graph = Graph(catalog, root, dependencies=(requested.ref,))
    wrong = Graph(catalog, root, dependencies=(unexpected.ref,))

    def changed(
        _requires: tuple[str, ...], _sources: Mapping[str, bool], **_kwargs: Path
    ) -> NativeGraph:
        return wrong._native.native

    monkeypatch.setattr(catalog._client, "install", changed)
    with pytest.raises(Conflict, match="resolved graph"):
        graph.get_with_sources((requested.ref,))


def test_unpinned_external_requirement_stays_at_resolved_revision(
    catalog: Catalog, checkout: Path, tmp_path: Path
) -> None:
    leaf = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc", "leaf", "rtl", "default", "1.0")),
    )
    parent = Ref.from_fields("soc", "parent", "rtl", "default", "1.0")
    LocalRecipe(PackageInput(parent, source=checkout), (str(leaf.ref),)).write(
        tmp_path / "external"
    )
    native = catalog._client.export_package(tmp_path / "external")
    assert native.root.ref is not None
    catalog._client.upload(native.root.ref.repr_notime())
    graph = Graph(
        catalog,
        PackageInput(Ref.from_fields("soc", "top", "rtl", "default", "1.0")),
        dependencies=(parent,),
    )
    LocalRecipe(PackageInput(leaf.ref, {"new": "revision"})).write(tmp_path / "new-leaf")
    catalog._client.upload(export_recipe(catalog, tmp_path / "new-leaf"))
    assert graph.get_with_sources((parent,))[0].source is not None
    assert catalog.get(leaf.ref).ref == leaf.ref
    with pytest.raises(Conflict, match="Multiple published recipe revisions"):
        catalog.get(leaf.ref.without_revision())


def test_required_parent_does_not_fetch_unselected_transitive_source(
    catalog: Catalog, checkout: Path, tmp_path: Path
) -> None:
    hidden_checkout = tmp_path / "hidden-checkout"
    shutil.copytree(checkout, hidden_checkout)
    hidden = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref.from_fields("soc", "hidden", "rtl", "default", "1.0"),
            source=hidden_checkout,
        ),
    )
    parent = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref.from_fields("soc", "parent", "rtl", "default", "1.0"),
            source=checkout,
        ),
        dependencies=(hidden.ref,),
    )
    graph = Graph(
        catalog,
        PackageInput(Ref.from_fields("soc", "top", "rtl", "default", "1.0")),
        dependencies=(parent.ref,),
    )
    hidden_checkout.rename(tmp_path / "offline-hidden")
    profile = catalog._client.home / "profiles/default"
    profile.write_text(profile.read_text() + "\n[conf]\ntools.build:download_source=True\n")
    fetched = graph.get_with_sources((parent.ref,))
    assert len(fetched) == 1 and fetched[0].source is not None
    assert (fetched[0].source / "cpu.sv").is_file()
    (tmp_path / "offline-hidden").rename(hidden_checkout)
    additional = graph.get_with_sources((hidden.ref, parent.ref))
    assert additional[0].source is not None
    assert additional[1] is fetched[0]


def test_metadata_only_record_is_not_installed_with_source_packages(
    catalog: Catalog, checkout: Path, tmp_path: Path
) -> None:
    metadata = Ref.from_fields("soc", "meta", "run", "default", "1.0")
    LocalRecipe(PackageInput(metadata, {"meta": True})).write(tmp_path / "recipe-only")
    catalog._client.upload(export_recipe(catalog, tmp_path / "recipe-only"))
    dependency = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc", "cpu", "rtl", "default", "1.0"), source=checkout),
    )
    graph = Graph(
        catalog,
        PackageInput(Ref.from_fields("soc", "top", "rtl", "default", "1.0")),
        dependencies=(metadata, dependency.ref),
    )
    fetched = graph.get_with_sources((dependency.ref, metadata))
    assert fetched[0].source is not None
    assert fetched[1].payload == {"meta": True}
    assert fetched[1].source is None and fetched[1].files == {}


def test_batch_files_do_not_require_scm_and_can_be_upgraded_to_sources(
    catalog: Catalog, checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = tmp_path / "result.lib"
    artifact.write_text("library")
    records = tuple(
        publish(
            catalog,
            FIXTURE_RECIPE,
            PackageInput(
                Ref.from_fields("soc", component, "rtl", "default", "1.0"),
                source=checkout,
                files={"result.lib": artifact},
            ),
        )
        for component in ("cpu", "gpio")
    )
    graph = Graph(
        catalog,
        PackageInput(Ref.from_fields("soc", "top", "rtl", "default", "1.0")),
        dependencies=tuple(record.ref for record in records),
    )
    calls: list[str] = []
    command = catalog._client.run

    def track(*arguments: str) -> object:
        calls.append(arguments[0])
        return command(*arguments)

    monkeypatch.setattr(catalog._client, "run", track)
    checkout.rename(tmp_path / "offline-checkout")
    artifact.unlink()
    fetched = graph.get(tuple(record.ref for record in records))
    assert all(record.source is None for record in fetched)
    assert all(record.files["result.lib"].read_text() == "library" for record in fetched)
    assert calls == ["install"]
    assert graph.get((records[0].ref,))[0] is fetched[0]
    (tmp_path / "offline-checkout").rename(checkout)
    sourced = graph.get_with_sources(tuple(record.ref for record in records))
    assert all(
        record.source is not None and (record.source / "cpu.sv").is_file() for record in sourced
    )
    assert tuple(record.files for record in sourced) == tuple(record.files for record in fetched)
    assert graph.get((records[0].ref,))[0] is sourced[0]
    assert graph.get_with_sources((records[1].ref,))[0] is sourced[1]
    assert calls == ["install", "install"]


def test_source_only_metadata_get_does_not_install(
    catalog: Catalog, checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dependency = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref.from_fields("soc", "cpu", "rtl", "default", "1.0"),
            source=checkout,
        ),
    )
    graph = Graph(
        catalog,
        PackageInput(Ref.from_fields("soc", "top", "rtl", "default", "1.0")),
        dependencies=(dependency.ref,),
    )

    def reject(*_arguments: str) -> object:
        raise AssertionError("A metadata-only get must not install or fetch SCM")

    monkeypatch.setattr(catalog._client, "run", reject)
    assert graph.get((dependency.ref,)) == (dependency,)
    assert graph.get(()) == ()


def test_published_graph_does_not_fetch_scm_enabled_by_profile(
    catalog: Catalog, checkout: Path, tmp_path: Path
) -> None:
    leaf = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref.from_fields("soc", "leaf", "rtl", "default", "1.0"),
            source=checkout,
        ),
    )
    parent = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc", "top", "rtl", "default", "1.0")),
        dependencies=(leaf.ref,),
    )
    checkout.rename(tmp_path / "offline-checkout")
    profile = catalog._client.home / "profiles/default"
    profile.write_text(profile.read_text() + "\n[conf]\nsoc.*:tools.build:download_source=True\n")
    graph = Graph(catalog, parent.ref)
    assert graph.requirements == (leaf.ref,)
    assert graph.get((leaf.ref,))[0].source is None
