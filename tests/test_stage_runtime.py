"""Exercise the public stage runtime without importing the example flow."""

from pathlib import Path

import pytest

from tests.helpers import locked_recipe
from tests.sandbox import Sandbox
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.recipes import ComponentRecipe, PackageRecipe, StageRecipe, one_of
from vectra.api.records import Record, Ref
from vectra.api.runtime import OutputKind, RecipeContext, StageContext, StagePackage, run_stage
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer


class ReportFile(OutputKind):
    SUMMARY = "summary"
    ARCHIVE = "archive"


class Report(StagePackage):
    stage = "report"
    schema_version = "1.0"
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
    assert report.has_output(ReportFile.ARCHIVE)
    assert report.published_schema_version == published.to_dict()["schema_version"] == "1.0"
    assert report.primary_ref == release.ref
    assert report.file(ReportFile.ARCHIVE) == tmp_path / "nfs/result.txt"
    assert report.file(ReportFile.SUMMARY).read_text() == "DRAFT"
    assert report.files["summary/result.txt"] == report.file(ReportFile.SUMMARY)
    assert report.files["archive/result.txt"] == report.file(ReportFile.ARCHIVE)
    assert len(report.files) == 2

    _check_new_graph(env, report)
    _check_changed_lock(env, recipe)
    _check_schema_upgrade(env)


class Review(Report):
    stage = "review"


class ReviewRecipe(StageRecipe):
    primary_stage = "source"
    inputs = (ReportRecipe,)
    result = Review


class ReviewStage(ReportStage):
    recipe = ReviewRecipe


def _check_new_graph(env: Sandbox, report: Report) -> None:
    class Prepare(Report):
        stage = "prepare"

    class PrepareRecipe(StageRecipe):
        primary_stage = "source"
        inputs = (Document,)
        result = Prepare

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            Document, "stage_recipes", classmethod(lambda _cls: (PrepareRecipe, ReportRecipe))
        )
        patch.setattr(ReportRecipe, "inputs", (PrepareRecipe,))
        assert _read_dependency(env).ref == report.ref
        with pytest.raises(InvalidPackage, match=r"requires upstream stages.*prepare"):
            ReportRecipe.bind_inputs({"source": "1.0"})


def _check_schema_upgrade(env: Sandbox) -> None:
    # Publish a newer release alongside the compatible 1.0 report.
    path = env.root / "v2/conanfile.py"
    path.parent.mkdir()
    path.write_text("""from tests.test_stage_runtime import Report, ReportRecipe

class ReportV2(Report):
    schema_version = "2.0"

class Recipe(ReportRecipe):
    component = "docs"
    version = "2.0"
    upstream = {"source": "1.0"}
    result = ReportV2
""")
    recipe = locked_recipe(env.catalog, path)
    published = recipe.publish(env.catalog, payload={"outputs": {}})
    assert published.schema_version == "2.0"
    expected = r"docs-report/2\.0.*published 2\.0.*Report supports 1\.x"
    for pinned in (False, True):
        with pytest.raises(InvalidPackage, match=expected):
            _read_dependency(env, pinned=pinned)

    review = env.root / "review/conanfile.py"
    review.parent.mkdir()
    review.write_text("""from tests.test_stage_runtime import ReviewRecipe

class Recipe(ReviewRecipe):
    component = "docs"
    upstream = {"report": "2.0"}
""")
    downstream = locked_recipe(env.catalog, review)
    with pytest.raises(InvalidPackage, match=expected):
        ReviewStage.from_recipe(env.catalog, downstream)

    workspace = Workspace(env.catalog, env.root / "workspace/conanws.yml")
    workspace.add(path.parent)
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(workspace.path.parent)
        editable = env.catalog.get(published.ref.without_revision())
        assert editable.is_editable and editable.schema_version == "2.0"
        with pytest.raises(InvalidPackage, match=expected):
            Report(editable)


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
    assert ReportRecipe.schema_version == Report.schema_version
    with pytest.raises(InvalidPackage, match="result package only"):

        class Conflicting(ReportRecipe):
            stage = "another"


def _report_record(version: str | None) -> Record:
    return Record(
        Ref("docs-report/1.0"),
        {"outputs": {"summary": "note.txt", "extra": "log.txt"}},
        stage="report",
        component="docs",
        primary_ref=Ref("docs/1.0#aaa"),
        schema_version=version,
        file_names=("note.txt", "log.txt"),
    )


def test_minor_versions_are_compatible_in_both_directions() -> None:
    class ExtendedReport(Report):
        schema_version = "1.10"

    for consumer, version in ((ExtendedReport, "1.0"), (Report, "1.10")):
        report = consumer(_report_record(version))
        assert report.published_schema_version == version
        assert report.has_output(ReportFile.SUMMARY)
        assert not report.has_output(ReportFile.ARCHIVE)
        with pytest.raises(InvalidPackage, match="does not provide archive"):
            report.file(ReportFile.ARCHIVE)


@pytest.mark.parametrize("version", [None, "1", "2.0.0", "1.x", "-1.0", "1.-1", ""])
def test_result_requires_explicit_major_and_minor(version: str | None) -> None:
    with pytest.raises(InvalidPackage, match=r"schema_version.*docs-report/1\.0"):
        _report_record(version)


def test_new_major_rejects_an_older_result() -> None:
    class ReportV2(Report):
        schema_version = "2.0"

    with pytest.raises(InvalidPackage, match=r"published 1\.5.*ReportV2 supports 2\.x"):
        ReportV2(_report_record("1.5"))


def test_schema_is_declared_on_the_result_class() -> None:
    with pytest.raises(InvalidPackage, match="Missing schema_version"):

        class Missing(StagePackage):
            stage = "missing"

    with pytest.raises(InvalidPackage, match="result package only"):

        class Duplicate(ReportRecipe):
            schema_version = "1.0"


def test_stage_rejects_duplicate_inputs() -> None:
    class Broken(StageRecipe):
        inputs = (ComponentRecipe, ComponentRecipe)

    with pytest.raises(InvalidPackage, match="Duplicate"):
        Broken.input_types()


def _read_dependency(env: Sandbox, *, pinned: bool = False) -> Report:
    path = env.root / "board/conanfile.py"
    path.parent.mkdir(exist_ok=True)
    path.write_text("""from vectra.api.recipes import ComponentRecipe

class Board(ComponentRecipe):
    name = "board"
    version = "1.0"
    requires_packages = ("docs/1.0",)
""")
    catalog = env.new_catalog()
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, ComponentRecipe)
    context = RecipeContext(catalog, recipe)
    if pinned:
        context.stage_plan.freeze(catalog).save(recipe.stage_lockfile)
    (report,) = context.dependencies(Report)
    return report


def test_flow_extension_keeps_the_same_final_result() -> None:
    class Extended(Document):
        @classmethod
        def stage_recipes(cls) -> tuple[type[StageRecipe], ...]:
            return (*super().stage_recipes(), ReviewRecipe)

    from vectra.api.stages import ComponentStages

    request = ComponentStages.from_recipe(Extended, Ref("docs/1.0#abc"), "123", {})
    assert request.graph == {"report": (), "review": ("report",)}
    assert request.targets == ("report",)
    assert request.ancestors["review"] == {"report"}
    with pytest.raises(InvalidPackage, match="at least two"):
        one_of(ReportRecipe)
