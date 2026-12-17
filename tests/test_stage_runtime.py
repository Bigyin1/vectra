"""Exercise the public stage runtime without importing the example flow."""

from pathlib import Path

import pytest

from tests.helpers import locked_recipe
from tests.sandbox import Sandbox
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.recipes import ComponentRecipe, PackageRecipe, StageRecipe, one_of
from vectra.api.records import Record
from vectra.api.runtime import OutputKind, RecipeContext, StageContext, StagePackage, run_stage
from vectra.testing import LocalServer


class ReportFile(OutputKind):
    SUMMARY = "summary"
    ARCHIVE = "archive"


class Report(StagePackage):
    stage = "report"
    required_outputs = frozenset({ReportFile.SUMMARY, ReportFile.ARCHIVE})
    external_outputs = frozenset({ReportFile.ARCHIVE})


class Document(ComponentRecipe):
    final_stage = "report"

    @classmethod
    def stage_recipes(cls) -> tuple[type[StageRecipe], ...]:
        return (ReportRecipe,)


class ReportRecipe(StageRecipe):
    primary_stage = "source"
    result = Report
    inputs = (Document,)


class ReportStage(StageContext):
    recipe = ReportRecipe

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
    primary = tmp_path / "source/conanfile.py"
    primary.parent.mkdir()
    (primary.parent / "input.txt").write_text("draft")
    primary.write_text("""from tests.test_stage_runtime import Document

class Recipe(Document):
    name = "docs"
    version = "1.0"
    artifacts = {"input.txt": "input.txt"}
""")
    release = locked_recipe(env.catalog, primary).publish(env.catalog)
    private = _publish_tools(env, tmp_path)
    path = tmp_path / "conanfile.py"
    path.write_text("""from tests.test_stage_runtime import ReportRecipe

class Recipe(ReportRecipe):
    component = "docs"
    requires_packages = ("tools/1.0",)
    upstream = {"source": "1.0"}
""")
    recipe = locked_recipe(env.catalog, path)
    context = ReportStage.from_recipe(env.catalog, recipe)
    assert context.primary_ref == release.ref
    assert context.upstream["source"].ref == release.ref
    assert context.inherited_stages == {}
    assert [item.ref for item in context.stage_dependencies] == [private.ref]
    assert not context.stage_plan.components
    assert context._graph.topological_refs == (release.ref,)
    with pytest.raises(InvalidPackage, match="Expected one upstream Report"):
        context.upstream_package(Report)

    local = run_stage(env.catalog, recipe, ReportStage)
    assert isinstance(local, dict)
    assert local[ReportFile.SUMMARY].is_relative_to(tmp_path / ".build")
    assert local[ReportFile.SUMMARY].read_text() == "DRAFT"

    published = run_stage(env.catalog, recipe, ReportStage, publish=True)
    assert isinstance(published, Record)
    report = _read_dependency(env)
    assert report.ref == published.ref
    assert report.primary_ref == release.ref
    assert report.file(ReportFile.ARCHIVE) == tmp_path / "nfs/result.txt"
    assert report.file(ReportFile.SUMMARY).read_text() == "DRAFT"
    assert report.files["summary/result.txt"] == report.file(ReportFile.SUMMARY)
    assert report.files["archive/result.txt"] == report.file(ReportFile.ARCHIVE)
    assert len(report.files) == 2

    _check_changed_lock(env, recipe)


def _publish_tools(env: Sandbox, tmp_path: Path) -> Record:
    tools = tmp_path / "tools/conanfile.py"
    tools.parent.mkdir()
    tools.write_text("""from tests.test_stage_runtime import Document

class Recipe(Document):
    name = "tools"
    version = "1.0"
""")
    return locked_recipe(env.catalog, tools).publish(env.catalog)


def _check_changed_lock(env: Sandbox, recipe: PackageRecipe) -> None:
    class ChangingLock(ReportStage):
        def run(self, directory: Path) -> dict[OutputKind, Path]:
            outputs = super().run(directory)
            self.lockfile.write_text("{}")
            return outputs

    with pytest.raises(Conflict, match=r"conan\.lock changed"):
        run_stage(env.catalog, recipe, ChangingLock, publish=True)


def test_stage_identity_comes_from_the_result() -> None:
    assert ReportRecipe.stage == Report.stage
    with pytest.raises(InvalidPackage, match="result package only"):

        class Conflicting(ReportRecipe):
            stage = "another"


def test_stage_rejects_duplicate_inputs() -> None:
    class Broken(StageRecipe):
        inputs = (ComponentRecipe, ComponentRecipe)

    with pytest.raises(InvalidPackage, match="Duplicate"):
        Broken.input_types()


def _read_dependency(env: Sandbox) -> Report:
    path = env.root / "board/conanfile.py"
    path.parent.mkdir()
    path.write_text("""from vectra.api.recipes import ComponentRecipe

class Board(ComponentRecipe):
    name = "board"
    version = "1.0"
    requires_packages = ("docs/1.0",)
""")
    catalog = env.new_catalog()
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, ComponentRecipe)
    (report,) = RecipeContext(catalog, recipe).dependencies(Report)
    return report


def test_flow_extension_keeps_the_same_final_result() -> None:
    class Review(Report):
        stage = "review"

    class ReviewRecipe(StageRecipe):
        primary_stage = "source"
        inputs = (ReportRecipe,)
        result = Review

    class Extended(Document):
        @classmethod
        def stage_recipes(cls) -> tuple[type[StageRecipe], ...]:
            return (*super().stage_recipes(), ReviewRecipe)

    from vectra.api.records import Ref
    from vectra.api.stages import MultiStageComponent

    request = MultiStageComponent.from_recipe(Extended, Ref("docs/1.0#abc"), "123", {})
    assert request.graph == {"report": (), "review": ("report",)}
    assert request.targets == ("report",)
    assert request.ancestors["review"] == {"report"}
    with pytest.raises(InvalidPackage, match="at least two"):
        one_of(ReportRecipe)
