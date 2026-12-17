"""Exercise the public stage runtime without importing the example flow."""

from pathlib import Path

import pytest

from tests.helpers import locked_recipe
from tests.sandbox import Sandbox
from vectra.api.errors import InvalidPackage
from vectra.api.records import Record, Ref
from vectra.api.runtime import OutputKind, StageContext, StagePackage, run_stage, stage_graph
from vectra.testing import LocalServer


class ReportFile(OutputKind):
    SUMMARY = "summary"
    ARCHIVE = "archive"


class Report(StagePackage):
    stage = "report"
    required_outputs = frozenset({ReportFile.SUMMARY, ReportFile.ARCHIVE})
    external_outputs = frozenset({ReportFile.ARCHIVE})


class ReportStage(StageContext):
    result = Report
    parents = (Record,)

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        source = self.upstream_package(Record).files["input.txt"]
        summary = directory / "result.txt"
        summary.write_text(source.read_text().upper())
        return {
            ReportFile.SUMMARY: summary,
            ReportFile.ARCHIVE: self.lockfile.parent / "nfs/result.txt",
        }


@pytest.mark.conan_remote
def test_custom_stage_without_rtl(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    primary = env.package(Ref("docs/1.0"), files={"input.txt": "draft"})
    primary.primary = True
    release = env.publish(primary)
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import StageRecipe

class Recipe(StageRecipe):
    component = "docs"
    stage = "report"
    primary_stage = "source"
    upstream = {"source": "1.0"}
""")
    recipe = locked_recipe(env.catalog, path)
    context = ReportStage.from_recipe(env.catalog, recipe)
    assert context.primary_ref == release.ref
    assert context.upstream["source"].ref == release.ref
    assert context.inherited_stages == {}
    with pytest.raises(InvalidPackage, match="Expected one upstream Report"):
        context.upstream_package(Report)

    local = run_stage(env.catalog, recipe, ReportStage)
    assert isinstance(local, dict)
    assert local[ReportFile.SUMMARY].is_relative_to(tmp_path / ".build")
    assert local[ReportFile.SUMMARY].read_text() == "DRAFT"

    published = run_stage(env.catalog, recipe, ReportStage, publish=True)
    assert isinstance(published, Record)
    report = Report(env.new_catalog().get(published.ref))
    assert report.primary_ref == release.ref
    assert report.file(ReportFile.ARCHIVE) == tmp_path / "nfs/result.txt"
    assert report.file(ReportFile.SUMMARY).read_text() == "DRAFT"
    assert set(report.files) == {"summary/result.txt", "archive/result.txt"}


def test_stage_graph_rejects_duplicate_producers() -> None:
    assert stage_graph(ReportStage) == {"report": ()}
    with pytest.raises(InvalidPackage, match="Duplicate stage 'report'"):
        stage_graph(ReportStage, ReportStage)
