"""Multi-stage workflows keep snapshots usable across failures and new publications."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest
from dulwich import porcelain
from dulwich.refs import Ref as GitRef
from dulwich.repo import Repo

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish, registry_refs
from tests.graph_helpers import Graph
from vectra._internal.errors import CatalogError, Conflict
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Record, Ref
from vectra._internal.publication import PackageInput

pytestmark = pytest.mark.conan_remote


@dataclass
class SourceHistory:
    """One package can advance while readers retain its previous files and Git commit."""

    publisher: Catalog
    local: PackageInput
    first: Record
    origin: Path

    def advance(self) -> Record:
        source = self.local.source
        assert source is not None
        (source / "cpu.sv").write_text("module cpu; wire updated; endmodule\n")
        porcelain.add(source, paths=["cpu.sv"])
        porcelain.commit(
            source,
            message=b"Update RTL",
            author=b"Tests <tests@example.invalid>",
            committer=b"Tests <tests@example.invalid>",
            sign=False,
        )
        porcelain.push(source, str(self.origin), refspecs="refs/heads/main", errstream=BytesIO())
        with Repo(source) as repo:
            repo.refs[GitRef(b"refs/remotes/origin/main")] = repo.head()
        self.local.files["report"].write_text("second")
        self.local.payload = {"generation": 2}
        return publish(self.publisher, FIXTURE_RECIPE, self.local, seed=True)


@pytest.fixture
def history(catalog: Catalog, checkout: Path, git_origin: Path, tmp_path: Path) -> SourceHistory:
    report = tmp_path / "report"
    report.write_text("first")
    local = PackageInput(
        Ref.from_fields("soc", "cpu", "rtl", None, "1.0"),
        {"generation": 1},
        source=checkout,
        files={"report": report},
    )
    return SourceHistory(catalog, local, publish(catalog, FIXTURE_RECIPE, local), git_origin)


def test_retry_publication_after_upload_failure_keeps_the_original_lock_choice(
    history: SourceHistory, tmp_path: Path
) -> None:
    local = PackageInput(Ref.from_fields("soc", "result", "be", "lib-lef", "1.0"))
    graph = Graph(history.publisher, local, dependencies=(history.first.ref.without_revision(),))
    lock = graph.create_lockfile(tmp_path / "result.lock")
    with (
        patch.object(history.publisher._client, "upload", side_effect=CatalogError("offline")),
        pytest.raises(CatalogError, match="offline"),
    ):
        publish(
            history.publisher,
            FIXTURE_RECIPE,
            local,
            dependencies=(history.first.ref.without_revision(),),
            lockfile=lock,
        )
    assert registry_refs(history.publisher, "*.result.*/*#*") == ()
    second = history.advance()
    published = publish(
        history.publisher,
        FIXTURE_RECIPE,
        local,
        dependencies=(history.first.ref.without_revision(),),
        lockfile=lock,
    )
    locked = Graph(history.publisher, local, dependencies=(history.local.ref,), lockfile=lock)
    assert locked.requirements == (history.first.ref,)
    assert Graph(history.publisher, published.ref).requirements == (second.ref,)
    assert len(registry_refs(history.publisher, "*.result.*/*#*")) == 1
    assert graph.info(history.first.ref).payload == {"generation": 1}


@pytest.mark.parametrize("reverse", [False, True])
def test_conflicting_diamond_revisions_do_not_damage_independent_snapshots(
    history: SourceHistory, reverse: bool
) -> None:
    left = publish(
        history.publisher,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc", "left", "rtl", None, "1.0")),
        dependencies=(history.first.ref,),
    )
    existing = Graph(history.publisher, left.ref)
    second = history.advance()
    right = publish(
        history.publisher,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc", "right", "rtl", None, "1.0")),
        dependencies=(second.ref,),
    )
    requirements = (right.ref, left.ref) if reverse else (left.ref, right.ref)
    with pytest.raises(Conflict):
        Graph(
            history.publisher,
            PackageInput(Ref.from_fields("soc", "top", "rtl", None, "1.0")),
            dependencies=requirements,
        )
    assert history.first.ref in {record.ref for record in existing.records}
    assert second.ref in {record.ref for record in Graph(history.publisher, right.ref).records}
