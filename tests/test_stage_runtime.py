"""Exercise the public stage runtime without importing the example flow."""

import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import ClassVar

import pytest
from typing_extensions import assert_type

from tests.fixture_git import git_repository, git_upstream
from tests.fixture_stages import IdentityPackage
from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.stages.component import requested_results
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.recipes import Component, PackageRecipe, StageRecipe
from vectra.api.records import Record, Ref
from vectra.api.runtime import (
    Artifact,
    GitSources,
    Package,
    Stage,
    StageContext,
    StageResult,
)
from vectra.api.runtime.context import RecipeContext
from vectra.api.runtime.execution import run_stage
from vectra.api.runtime.stage import Upstream
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer


class DocumentContext(RecipeContext):
    pass


class ReportFile:
    SUMMARY = "summary"
    ARCHIVE = "archive"


class Report(Package):
    schema_version = "1.0"
    summary = Artifact()
    archive = Artifact(external=True)


def build_report(ctx: StageContext, directory: Path) -> StageResult:
    source = ctx.upstream[SOURCE_DOCUMENT].files["input.txt"]
    summary = directory / "result.txt"
    summary.write_text(source.read_text().upper())
    return StageResult(
        {
            ReportFile.SUMMARY: summary,
            ReportFile.ARCHIVE: ctx.lockfile.parent / "nfs/result.txt",
        }
    )


REPORT = Stage(name="report", result=Report, context=StageContext, run=build_report)


SOURCE_DOCUMENT = Stage("source", IdentityPackage, StageContext)


class Document(StageRecipe):
    component_type = Component(primary=SOURCE_DOCUMENT)


class ReportRecipe(StageRecipe):
    component_type = Document.component_type
    stage = REPORT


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
    release = env.catalog.context(
        locked_recipe(env.catalog, primary), expected=StageContext
    ).publish()
    private = _publish_tools(env, tmp_path)
    path = tmp_path / "conanfile.py"
    path.write_text("""from tests.test_stage_runtime import ReportRecipe, Document

class Recipe(ReportRecipe):
    component = "docs"
    requires_packages = ("tools/1.0",)
    upstream = {Document.stage: "1.0"}
""")
    recipe = locked_recipe(env.catalog, path)
    assert isinstance(recipe, ReportRecipe)
    _check_stage_inputs(env.catalog, recipe, release, private)

    local = run_stage(env.catalog, recipe)
    assert isinstance(local, StageResult)
    assert local.outputs[ReportFile.SUMMARY].is_relative_to(tmp_path / ".build")
    assert local.outputs[ReportFile.SUMMARY].read_text() == "DRAFT"
    _check_local_report(local)

    with trace_operations() as trace:
        published = run_stage(env.new_catalog(), recipe, publish=True)
    # The report reads the source but never opens the private tools archive.
    assert trace.package_downloads == 1
    assert isinstance(published, Record)
    report = _read_dependency(env)
    with pytest.raises(InvalidPackage, match="Expected a primary package"):
        _ = env.catalog.context(published.ref).components
    assert report.ref == published.ref
    assert report.has_output(ReportFile.ARCHIVE)
    assert report.published_schema_version == published.to_dict()["schema_version"] == "1.0"
    assert report.primary_ref == release.ref
    assert report.file(ReportFile.ARCHIVE) == tmp_path / "nfs/result.txt"
    assert report.file(ReportFile.SUMMARY).read_text() == "DRAFT"
    assert report.files["summary/result.txt"] == report.file(ReportFile.SUMMARY)
    assert report.files["archive/result.txt"] == report.file(ReportFile.ARCHIVE)
    assert len(report.files) == 2

    _check_primary_only(env)
    _check_changed_lock(env, recipe)
    _check_schema_upgrade(env)


def _check_local_report(local: StageResult) -> None:
    root = local.outputs[ReportFile.SUMMARY].parents[2]
    snapshot = json.loads((root / "result.json").read_text())
    assert set(snapshot["files"]) == {"summary/result.txt"}
    assert snapshot["vectra"]["external_files"] == {
        "archive/result.txt": str(local.outputs[ReportFile.ARCHIVE])
    }


class Review(Report):
    pass


REVIEW = Stage(name="review", result=Review, context=StageContext)


class ReviewRecipe(StageRecipe):
    component_type = Document.component_type
    stage = REVIEW


def _check_stage_inputs(
    catalog: Catalog, recipe: StageRecipe, release: Record, private: Record
) -> None:
    with (
        trace_operations() as trace,
        pytest.raises(InvalidPackage, match="Expected DocumentContext"),
    ):
        catalog.context(recipe, expected=DocumentContext)
    assert not trace.commands
    context = catalog.context(recipe, expected=StageContext)
    assert context.primary_ref == release.ref
    source = assert_type(context.upstream[SOURCE_DOCUMENT], IdentityPackage)
    assert source.ref == release.ref
    assert source.published_schema_version == release.schema_version == "1.0"
    assert SOURCE_DOCUMENT in context.upstream
    assert context.upstream.get(SOURCE_DOCUMENT) is source is context.upstream["source"]
    assert tuple(context.private) == ("tools",)
    assert context.private.direct == (context.private["tools"],)
    assert context.private["tools"].ref == private.ref
    assert [item.ref.package_name for item in context.private.topological()] == ["base", "tools"]
    assert not context.components
    assert context._graph.topological_refs == (release.ref,)
    with pytest.raises(KeyError):
        _ = context.upstream[REPORT]


def _check_primary_only(env: Sandbox) -> None:
    path = env.root / "primary-only/conanfile.py"
    path.parent.mkdir()
    path.write_text("""from tests.fixture_stages import IdentityRecipe

class Board(IdentityRecipe):
    name = "board"
    version = "1.0"
    requires_packages = ("docs/1.0",)
""")
    recipe = locked_recipe(env.catalog, path)
    assert isinstance(recipe, StageRecipe)
    context = assert_type(env.catalog.context(recipe), StageContext)
    assert context.is_primary and context.stage.result is IdentityPackage
    assert tuple(context.components) == ("docs",)
    docs = context.components["docs"]
    assert docs.ref.package_name == "docs"
    source = assert_type(docs.result(SOURCE_DOCUMENT), IdentityPackage)
    assert source.ref == docs.ref
    assert source.files["input.txt"].read_text() == "draft"
    assert context.components.get("unknown") is None
    assert context._stage_plan.freeze(env.catalog).components == {}
    assert assert_type(docs.result(), Package) is source
    assert docs.primary_stage is docs.final_stage is SOURCE_DOCUMENT
    with pytest.raises(InvalidPackage, match="component_results"):
        context.components["docs"].result(REPORT)


def _check_schema_upgrade(env: Sandbox) -> None:
    # Publish a newer release alongside the compatible 1.0 report.
    path = env.root / "v2/conanfile.py"
    path.parent.mkdir()
    path.write_text("""from dataclasses import replace
from tests.test_stage_runtime import REPORT, Report, ReportRecipe, Document

class ReportV2(Report):
    schema_version = "2.0"

class Recipe(ReportRecipe):
    component = "docs"
    version = "2.0"
    upstream = {Document.stage: "1.0"}
    stage = replace(REPORT, result=ReportV2)
""")
    recipe = locked_recipe(env.catalog, path)
    assert isinstance(recipe, StageRecipe)
    with pytest.raises(InvalidPackage, match=r"StageContext\.publish"):
        recipe.publish(env.catalog, payload={"outputs": {}})
    context = env.catalog.context(recipe)
    assert isinstance(context, StageContext)
    with pytest.raises(InvalidPackage, match="missing outputs: archive, summary"):
        context.publish(StageResult({}))
    with pytest.raises(InvalidPackage, match="reserves the outputs"):
        context.publish(StageResult({}, {"outputs": {}}))
    published = context.publish(build_report(context, path.parent))
    assert published.schema_version == "2.0"
    expected = r"docs-report/2\.0.*published 2\.0.*Report supports 1\.x"
    for pinned in (False, True):
        with trace_operations() as trace, pytest.raises(InvalidPackage, match=expected):
            _read_dependency(env, pinned=pinned)
        assert trace.package_downloads == 0

    review = env.root / "review/conanfile.py"
    review.parent.mkdir()
    review.write_text("""from tests.test_stage_runtime import ReviewRecipe, REPORT

class Recipe(ReviewRecipe):
    component = "docs"
    upstream = {REPORT: "2.0"}
""")
    downstream = locked_recipe(env.catalog, review)
    with pytest.raises(InvalidPackage, match=expected):
        env.catalog.context(downstream)

    workspace = Workspace(env.catalog, env.root / "workspace/conanws.yml")
    workspace.add(path.parent)
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(workspace.path.parent)
        editable = env.catalog.get(published.ref.without_revision())
        assert editable.is_editable and editable.schema_version == "2.0"
        with pytest.raises(InvalidPackage, match=expected):
            Report(editable)


def _publish_tools(env: Sandbox, tmp_path: Path) -> Record:
    base = tmp_path / "base/conanfile.py"
    base.parent.mkdir()
    base.write_text("""from tests.test_stage_runtime import Document
class Base(Document):
    name = "base"
    version = "1.0"
""")
    env.catalog.context(locked_recipe(env.catalog, base), expected=StageContext).publish()
    tools = tmp_path / "tools/conanfile.py"
    tools.parent.mkdir()
    (tools.parent / "unused.txt").write_text("private")
    tools.write_text("""from tests.test_stage_runtime import Document

class Recipe(Document):
    name = "tools"
    version = "1.0"
    artifacts = {"unused.txt": "unused.txt"}
    requires_packages = ("base/1.0",)
""")
    return env.catalog.context(locked_recipe(env.catalog, tools), expected=StageContext).publish()


def _check_changed_lock(env: Sandbox, recipe: PackageRecipe) -> None:
    def change_lock(ctx: StageContext, directory: Path) -> StageResult:
        outputs = build_report(ctx, directory)
        ctx.lockfile.write_text("{}")
        return outputs

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ReportRecipe, "stage", replace(REPORT, run=change_lock))
        with pytest.raises(Conflict, match=r"conan\.lock changed"):
            run_stage(env.catalog, recipe, publish=True)


def test_stage_identity_and_result_schema() -> None:
    assert ReportRecipe.stage is REPORT
    assert REPORT.result is Report
    with pytest.raises(InvalidPackage, match="Component object"):
        type("Conflicting", (ReportRecipe,), {"component_type": Document})
    with pytest.raises(InvalidPackage, match="Stage object"):
        type("Conflicting", (ReportRecipe,), {"stage": "another"})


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


def test_upstream_stage_preserves_the_declared_result_type() -> None:
    report = Report(_report_record("1.0"))
    inputs = Upstream({"report": report})
    assert_type(REPORT, Stage[Report, StageContext])
    typed = assert_type(inputs[REPORT], Report)
    assert typed is assert_type(inputs["report"], Package) is report
    assert inputs[replace(REPORT)] is report
    with pytest.raises(InvalidPackage, match="returns Report, expected Review"):
        _ = inputs[replace(REVIEW, name="report")]
    with pytest.raises(KeyError, match="review"):
        _ = inputs[REVIEW]


def test_upstream_optional_inputs_accept_stages_and_names() -> None:
    report = Report(_report_record("1.0"))
    inputs = Upstream({"report": report})
    assert REPORT in inputs and "report" in inputs
    assert REVIEW not in inputs and "review" not in inputs
    assert list(inputs) == list(inputs.keys()) == ["report"]
    assert list(inputs.items()) == [("report", report)]
    assert assert_type(inputs.get(REPORT), Report | None) is report
    assert assert_type(inputs.get(REPORT, "missing"), Report | str) is report
    assert assert_type(inputs.get("report"), Package | None) is report
    assert inputs.get(replace(REPORT)) is inputs.get("report") is report
    assert inputs.get(REVIEW) is inputs.get("review") is None
    assert inputs.get(REVIEW, report) is inputs.get("review", report) is report


def test_upstream_optional_lookup_rejects_an_incompatible_stage() -> None:
    inputs = Upstream({"report": Report(_report_record("1.0"))})
    wrong = replace(REVIEW, name="report")
    with pytest.raises(InvalidPackage, match="returns Report, expected Review"):
        inputs.get(wrong, None)
    with pytest.raises(InvalidPackage, match="returns Report, expected Review"):
        _ = wrong in inputs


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


@pytest.mark.parametrize("version", [None, "1", "2.0.0", "1.x", "-1.0"])
def test_result_requires_explicit_major_and_minor(version: str | None) -> None:
    with pytest.raises(InvalidPackage, match=r"schema_version.*docs-report/1\.0"):
        _report_record(version)


def test_new_major_rejects_an_older_result() -> None:
    class ReportV2(Report):
        schema_version = "2.0"

    with pytest.raises(InvalidPackage, match=r"published 1\.5.*ReportV2 supports 2\.x"):
        ReportV2(_report_record("1.5"))


def test_schema_is_declared_on_the_result_class() -> None:
    with pytest.raises(InvalidPackage, match="requires a Package subclass"):
        Stage("raw", Record, StageContext)  # type: ignore[type-var]

    with pytest.raises(InvalidPackage, match="Missing schema_version"):

        class Missing(Package):
            pass

        Stage("missing", Missing, StageContext)

    with pytest.raises(InvalidPackage, match="result package only"):

        class Duplicate(ReportRecipe):
            schema_version = "1.0"


def test_component_has_one_final_stage() -> None:
    with pytest.raises(InvalidPackage, match="single Stage"):
        Component(primary=Document.stage, final=(REPORT, REVIEW))  # type: ignore[arg-type]  # Intentional invalid endpoint.
    with pytest.raises(InvalidPackage, match="reuse the primary name"):
        Component(primary=Document.stage, final=replace(REPORT, name="source"))


def _read_dependency(env: Sandbox, *, pinned: bool = False) -> Report:
    path = env.root / "board/conanfile.py"
    path.parent.mkdir(exist_ok=True)
    path.write_text("""from tests.fixture_stages import IdentityRecipe

class Board(IdentityRecipe):
    name = "board"
    version = "1.0"
    requires_packages = ("docs/1.0",)
    from tests.test_stage_runtime import REPORT
    component_results = {"docs": {REPORT: "latest"}}
""")
    catalog = env.new_catalog()
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, StageRecipe)
    context = catalog.context(recipe)
    if pinned:
        recipe.lock_components(catalog)
    docs = context.components["docs"]
    typed = assert_type(docs.result(REPORT), Report)
    assert docs.selected_stages == {"source", "report"}
    assert typed is docs.result(REPORT)
    with pytest.raises(InvalidPackage, match="Selected stages: report, source"):
        docs.result(REVIEW)
    with pytest.raises(InvalidPackage, match="returns Report, expected Review"):
        docs.result(replace(REVIEW, name="report"))
    return typed


def test_result_names_must_be_unique_after_normalization() -> None:
    class Consumer(StageRecipe):
        component_results: ClassVar[Mapping[str, Mapping[Stage, str]]] = {
            "docs": {REPORT: "latest", replace(REPORT): "1.0"}
        }

    with pytest.raises(InvalidPackage, match="Duplicate result"):
        requested_results(Consumer.component_results)


def test_duplicate_upstream_names() -> None:
    with pytest.raises(InvalidPackage, match="Duplicate upstream"):
        duplicate: dict[Stage, str] = {REPORT: "1.0", replace(REPORT): "1.0"}
        ReviewRecipe._bind_inputs(duplicate)


def test_stage_roles_are_strings(tmp_path: Path) -> None:
    from enum import Enum

    class Role(str, Enum):
        SUMMARY = "summary"

    assert Report(_report_record("1.0")).has_output(Role.SUMMARY)
    assert Report(_report_record("1.0")).has_output("summary")
    with pytest.raises(InvalidPackage, match="non-empty string"):
        StageResult({"": tmp_path})


class SourcePackage(Package):
    schema_version = "1.3"


SOURCE = Stage("source", SourcePackage, StageContext)


class TypedDocument(StageRecipe):
    component_type = Component(primary=SOURCE)


@pytest.mark.conan_remote
def test_typed_primary_producer(catalog: Catalog, tmp_path: Path) -> None:
    primary = tmp_path / "conanfile.py"
    (tmp_path / "input.txt").write_text("draft")
    primary.write_text("""from tests.test_stage_runtime import TypedDocument

class Recipe(TypedDocument):
    name = "document"
    version = "1.0"
    artifacts = {"input.txt": "input.txt"}
""")
    published = catalog.context(locked_recipe(catalog, primary), expected=StageContext).publish()
    assert published.schema_version == "1.3"
    path = tmp_path / "consumer/conanfile.py"
    path.parent.mkdir()
    path.write_text("""from tests.fixture_stages import IdentityRecipe

class Recipe(IdentityRecipe):
    name = "reader"
    version = "1.0"
    requires_packages = ("document/1.0",)
""")
    context = catalog.context(locked_recipe(catalog, path))
    dependency = context.components["document"]
    typed = assert_type(dependency.result(SOURCE), SourcePackage)
    assert dependency.selected_stages == {"source"}
    assert dependency.result() is typed
    assert typed.file("input.txt").read_text() == "draft"
    assert context.graph.info(published.ref).schema_version == typed.published_schema_version
    with pytest.raises(InvalidPackage, match="returns SourcePackage, expected Report"):
        dependency.result(replace(REPORT, name="source"))


def test_primary_refuses_upstream_inputs(catalog: Catalog, tmp_path: Path) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text("""from tests.test_stage_runtime import REPORT
from tests.fixture_stages import IdentityRecipe

class Recipe(IdentityRecipe):
    name = "docs"
    version = "1.0"
    upstream = {REPORT: "1.0"}
""")
    from vectra.api.errors import CatalogError

    with pytest.raises(CatalogError, match="A primary stage cannot have upstream inputs"):
        catalog.read_recipe(path)


def test_upstream_requires_exact_result_type() -> None:
    class ReportV2(Report):
        schema_version = "2.0"

    report = ReportV2(_report_record("2.0"))
    inputs = Upstream({"report": report})
    with pytest.raises(InvalidPackage, match="returns ReportV2, expected Report"):
        _ = inputs[REPORT]
    assert inputs[replace(REPORT, result=ReportV2)] is report


def test_generated_primary_checks_files(catalog: Catalog, tmp_path: Path) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text("""from tests.test_stage_runtime import TypedDocument, SOURCE, StageResult
from dataclasses import replace

def build(ctx, folder):
    return StageResult({"source": folder / "missing.txt"})

class Recipe(TypedDocument):
    name = "document"
    version = "1.0"
    from vectra.api.recipes import Component
    component_type = Component(primary=replace(SOURCE, run=build))
""")
    recipe = locked_recipe(catalog, path)
    with pytest.raises(InvalidPackage, match=r"not a regular file.*missing.txt"):
        run_stage(catalog, recipe)


class GitDocument(SourcePackage):
    schema_version = "2.0"
    sources = GitSources()


GIT_SOURCE = Stage("source", GitDocument, StageContext)


class GitRecipe(StageRecipe):
    component_type = Component(primary=GIT_SOURCE)


@pytest.mark.conan_remote
def test_new_stage_consumes_existing_git_primary(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    project = git_repository(
        tmp_path / "docs",
        {
            "input.txt": "original",
            "conanfile.py": """from tests.test_stage_runtime import GitRecipe

class Recipe(GitRecipe):
    name = "docs"
    version = "1.0"
""",
        },
    )
    git_upstream(project, tmp_path / "origin.git")
    release = env.catalog.context(
        locked_recipe(env.catalog, project / "conanfile.py", commit=True), expected=StageContext
    ).publish()
    tool = tmp_path / "extension/conanfile.py"
    tool.parent.mkdir()
    tool.write_text("""
from tests.test_stage_runtime import GitRecipe, GIT_SOURCE, GitDocument, Report
from vectra.api.runtime import Stage, StageContext
from vectra.api.recipes import StageRecipe

class Recipe(StageRecipe):
    stage = Stage("extra", Report, StageContext)
    component_type = GitRecipe.component_type
    component = "docs"
    upstream = {GIT_SOURCE: "1.0"}
""")
    reader = env.new_catalog()
    context = reader.context(locked_recipe(reader, tool), expected=StageContext)
    source = context.upstream[GIT_SOURCE]
    assert source.ref == release.ref
    assert source.sources and (source.sources / "input.txt").read_text() == "original"
    with pytest.raises(InvalidPackage, match="returns GitDocument, expected SourcePackage"):
        _ = context.upstream[SOURCE]

    _check_git_dependency(env.new_catalog(), tmp_path)


def _check_git_dependency(client: Catalog, tmp_path: Path) -> None:
    board = tmp_path / "board/conanfile.py"
    board.parent.mkdir()
    board.write_text("""from tests.fixture_stages import IdentityRecipe

class Recipe(IdentityRecipe):
    name = "board"
    version = "1.0"
    requires_packages = ("docs/1.0",)
""")
    context = client.context(locked_recipe(client, board))
    docs = context.components["docs"]
    typed = docs.result(GIT_SOURCE)
    assert typed.sources and (typed.sources / "input.txt").read_text() == "original"
    with pytest.raises(InvalidPackage, match="returns GitDocument, expected SourcePackage"):
        docs.result(SOURCE)


def test_duplicate_and_invalid_providers() -> None:
    with pytest.raises(InvalidPackage, match="Duplicate stage"):
        ReviewRecipe._bind_inputs({REVIEW: "1.0"})
    with pytest.raises(InvalidPackage, match="returns IdentityPackage, expected Report"):
        ReviewRecipe._bind_inputs({replace(REPORT, name="source"): "1.0"})


def test_checkout_visibility_depends_on_the_result_contract(tmp_path: Path) -> None:
    record = Record(Ref("docs/1.0"), primary=True, has_source=True, schema_version="2.0")
    checkout = record._with_contents(source=tmp_path, is_editable=True)

    class GeneratedDocument(Package):
        schema_version = "2.0"

    assert checkout.source == tmp_path
    assert GitDocument(checkout).sources == tmp_path
    assert not hasattr(GeneratedDocument(checkout), "sources")
    with pytest.raises(InvalidPackage, match="with_sources=True"):
        _ = GitDocument(record).sources
    with pytest.raises(InvalidPackage, match="Missing Git sources"):
        GitDocument(Record(Ref("docs/1.0"), primary=True, schema_version="2.0"))


class PublishedSources(Package):
    schema_version = "1.0"
    sources = GitSources()


PUBLISHED_SOURCES = Stage("scripts", PublishedSources, StageContext)


@pytest.mark.conan_remote
def test_git_sources_as_a_downstream_artifact(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    _publish_tools(env, tmp_path)
    project = git_repository(
        tmp_path / "scripts",
        {
            "build.tcl": "set name scripts",
            "conanfile.py": """from tests.test_stage_runtime import PUBLISHED_SOURCES, Document
from vectra.api.recipes import StageRecipe

class Recipe(StageRecipe):
    component = "tools"
    component_type = Document.component_type
    stage = PUBLISHED_SOURCES
    upstream = {Document.stage: "1.0"}
""",
        },
    )
    git_upstream(project, tmp_path / "scripts.git")
    recipe = locked_recipe(env.catalog, project / "conanfile.py", commit=True)
    context = env.catalog.context(recipe, expected=StageContext)
    release = context.publish(StageResult({}))
    assert release.has_source and release.binary_ref
    _read_pinned_git_result(env.new_catalog(), tmp_path, release)
    _read_git_upstream(env.new_catalog(), tmp_path, release)
    _check_locked_sources_in_workspace(env.new_catalog(), tmp_path, release)


def _check_locked_sources_in_workspace(client: Catalog, root: Path, release: Record) -> None:
    workspace = Workspace(client, root / "editable/conanws.yml")
    workspace.add(root / "scripts")
    (root / "scripts/build.tcl").write_text("unpublished changes")
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(workspace.path.parent)
        recipe = client.read_recipe(root / "consumer/conanfile.py")
        scripts = client.context(recipe).components["tools"].result(PUBLISHED_SOURCES)
        _check_scripts(scripts, release)


def _check_scripts(package: PublishedSources, release: Record) -> None:
    assert package.ref == release.ref
    assert package.sources and (package.sources / "build.tcl").read_text() == "set name scripts"


def _read_pinned_git_result(client: Catalog, root: Path, release: Record) -> None:
    path = root / "consumer/conanfile.py"
    path.parent.mkdir()
    path.write_text("""from tests.test_stage_runtime import PUBLISHED_SOURCES
from tests.fixture_stages import IdentityRecipe

class Consumer(IdentityRecipe):
    name = "consumer"
    version = "1.0"
    requires_packages = ("tools/1.0",)
    component_results = {"tools": {PUBLISHED_SOURCES: "latest"}}
""")
    recipe = locked_recipe(client, path)
    assert isinstance(recipe, StageRecipe)
    with trace_operations() as trace:
        recipe.lock_components(client)
    assert not trace.source_clones
    context = client.context(recipe)
    package = context.components["tools"].result(PUBLISHED_SOURCES)
    _check_scripts(package, release)
    assert release.binary_ref
    wrong = release.binary_ref.partition(":")[0] + ":abc#def"
    with pytest.raises(Conflict, match="differs from the locked result"):
        client.get(wrong, with_sources=True)


def _read_git_upstream(client: Catalog, root: Path, release: Record) -> None:
    path = root / "check/conanfile.py"
    path.parent.mkdir()
    path.write_text("""
from tests.test_stage_runtime import Document, PUBLISHED_SOURCES, PublishedSources
from vectra.api.recipes import StageRecipe
from vectra.api.runtime import Stage, StageContext

class Check(StageRecipe):
    component = "tools"
    component_type = Document.component_type
    stage = Stage("check", PublishedSources, StageContext)
    upstream = {PUBLISHED_SOURCES: "1.0"}
""")
    context = client.context(locked_recipe(client, path), expected=StageContext)
    _check_scripts(context.upstream[PUBLISHED_SOURCES], release)
