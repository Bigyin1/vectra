"""Conan performs resolution once; direct queries read canonical requirements."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from tests.graph_helpers import Graph
from tests.helpers import local_record
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Record, Ref


@pytest.mark.parametrize("locked", [False, True])
def test_materialize_uses_published_requirements_without_project_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, locked: bool, *, catalog: Catalog
) -> None:
    catalog = Catalog(catalog._client.home)
    rtl = publish(
        catalog,
        FIXTURE_RECIPE,
        local_record(Record(Ref.from_fields("soc", "cpu", "rtl", None, "1.0"))),
    )
    artifact = tmp_path / "cpu.lib"
    artifact.write_text("library(cpu) {}")
    record = publish(
        catalog,
        FIXTURE_RECIPE,
        local_record(
            Record(Ref.from_fields("soc", "cpu", "be", "lib-lef", "4.0")),
            files={"cpu.lib": artifact},
        ),
        dependencies=(rtl.ref,),
    )
    project = Graph(
        catalog,
        local_record(Record(Ref.from_fields("soc", "top", "rtl", None, "1.0"))),
        dependencies=(record.ref,),
    )
    lock = project.create_lockfile(tmp_path / "conan.lock") if locked else None
    assert record in project.records
    if lock:
        lock.unlink()
    caller = tmp_path / "caller"
    caller.mkdir()
    (caller / "conan.lock").write_text("unrelated malformed lockfile")
    monkeypatch.chdir(caller)
    operations: list[tuple[str, ...]] = []
    run = catalog._client.run

    def track(*arguments: str) -> object:
        operations.append(arguments)
        return run(*arguments)

    monkeypatch.setattr(catalog._client, "run", track)
    package = catalog.get(record.ref)
    assert package.files["cpu.lib"].read_text() == artifact.read_text()
    assert {path.name for path in caller.iterdir()} == {"conan.lock"}
    assert sum(args[0] == "install" for args in operations) == 1
    assert not any(args[:2] == ("graph", "info") or args[0] == "lock" for args in operations)
