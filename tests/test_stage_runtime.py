"""Exercise the public stage runtime without importing the example flow."""

from dataclasses import replace
from pathlib import Path

import pytest
from typing_extensions import assert_type

from tests.fixture_git import git_repository, git_upstream
from tests.fixture_stages import IdentityPackage
from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.recipes import PackageRecipe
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
    source = ctx.dependencies["docs"].files["input.txt"]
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


class Document(PackageRecipe):
    stage = SOURCE_DOCUMENT


class ReportRecipe(PackageRecipe):
    stage = REPORT


@pytest.mark.conan_remote
def test_custom_stage_without_rtl(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    source_recipe = tmp_path / "source/conanfile.py"
    source_recipe.parent.mkdir()
    (source_recipe.parent / "input.txt").write_text("draft")
    source_recipe.write_text("""from tests.test_stage_runtime import Document

class Recipe(Document):
    name = "docs"
    version = "1.0"
    artifacts = {"input.txt": "input.txt"}
""")
    release = env.catalog.context(
        locked_recipe(env.catalog, source_recipe), expected=StageContext
    ).publish()
    private = _publish_tools(env, tmp_path)
    path = tmp_path / "conanfile.py"
    path.write_text("""from tests.test_stage_runtime import ReportRecipe

class Recipe(ReportRecipe):
    name = "daily-summary"
    version = "2.0"
    requires = ("docs/1.0", "tools/1.0")
""")
    recipe = locked_recipe(env.catalog, path)
    assert isinstance(recipe, ReportRecipe)
    _check_stage_inputs(env.catalog, recipe, release, private)

    local = run_stage(env.catalog, recipe)
    assert isinstance(local, StageResult)
    assert local.outputs[ReportFile.SUMMARY].is_relative_to(tmp_path / ".build")
    assert local.outputs[ReportFile.SUMMARY].read_text() == "DRAFT"

    with trace_operations() as trace:
        published = run_stage(env.new_catalog(), recipe, publish=True)
    # The report reads the source but never opens the private tools archive.
    assert trace.package_downloads == 1
    assert isinstance(published, Record)
    report = Report(env.new_catalog().get(published.ref))
    assert env.catalog.context(published.ref).dependencies["docs"].ref == release.ref
    assert report.ref == published.ref
    assert report.has_output(ReportFile.ARCHIVE)
    assert report.published_schema_version == published.to_dict()["schema_version"] == "1.0"
    assert report.file(ReportFile.ARCHIVE) == tmp_path / "nfs/result.txt"
    assert report.file(ReportFile.SUMMARY).read_text() == "DRAFT"
    assert report.files["summary/result.txt"] == report.file(ReportFile.SUMMARY)
    assert report.files["archive/result.txt"] == report.file(ReportFile.ARCHIVE)
    assert len(report.files) == 2

    _check_changed_lock(env, recipe)


def _check_stage_inputs(
    catalog: Catalog, recipe: PackageRecipe, release: Record, private: Record
) -> None:
    with (
        trace_operations() as trace,
        pytest.raises(InvalidPackage, match="Expected DocumentContext"),
    ):
        catalog.context(recipe, expected=DocumentContext)
    assert not trace.commands
    context = catalog.context(recipe, expected=StageContext)
    inputs = context.dependencies
    assert inputs["tools"].ref == private.ref
    assert inputs["docs"].ref == release.ref
    assert "base" not in inputs
    order = [item.ref.package_name for item in inputs.topological()]
    assert order.index("base") < order.index("tools")
    assert len(inputs.all(IdentityPackage)) == 2
    assert (
        assert_type(inputs.one(IdentityPackage, name="tools"), IdentityPackage).ref == private.ref
    )
    with pytest.raises(InvalidPackage, match="exactly one IdentityPackage"):
        inputs.one(IdentityPackage)
    with pytest.raises(InvalidPackage, match="exactly one Report"):
        inputs.one(Report)
    assert inputs.is_ancestor(Ref("base/1.0"), private.ref)
    assert not inputs.is_ancestor(private.ref, private.ref)
    assert not inputs.is_ancestor(release.ref, private.ref)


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
    requires = ("base/1.0",)
""")
    return env.catalog.context(locked_recipe(env.catalog, tools), expected=StageContext).publish()


@pytest.mark.conan_remote
def test_upstream_and_other_inputs_share_one_graph(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    tools = _publish_tools(env, tmp_path)
    base = env.catalog.info(Ref("base/1.0"))
    path = tmp_path / "conanfile.py"
    path.write_text(f"""from tests.test_stage_runtime import Document

class Project(Document):
    name = "manual"
    version = "1.0"
    upstream = "{tools.ref}"
    requires = "base/1.0"
""")
    recipe = locked_recipe(env.catalog, path)
    ctx = env.catalog.context(recipe)
    with trace_operations() as trace:
        assert set(ctx.upstream) == {"tools"}
        assert set(ctx.dependencies) == {"base"}
        assert ctx.upstream.one(IdentityPackage).ref == tools.ref
        assert ctx.dependencies.one(IdentityPackage).ref == base.ref
        assert ctx.upstream.all(IdentityPackage) == (ctx.upstream["tools"],)
        with pytest.raises(InvalidPackage, match=r"ctx\.upstream"):
            ctx.upstream.one(IdentityPackage, name="base")
        assert [p.ref for p in ctx.upstream.topological()] == [base.ref, tools.ref]
        assert [p.ref for p in ctx.dependencies.topological()] == [base.ref]
        assert ctx.upstream.is_ancestor(base.ref, tools.ref)
        published = ctx.publish()
    assert sum(cmd[:2] == ("graph", "info") for cmd in trace.commands) == 1
    stored = env.new_catalog().context(published.ref)
    assert stored.upstream.one(IdentityPackage).ref == tools.ref
    assert stored.dependencies.one(IdentityPackage).ref == base.ref


@pytest.mark.parametrize(
    "declarations",
    [
        {"upstream": "netlist/1.0", "requires": "netlist/2.0"},
        {"upstream": "netlist/1.0", "dev_requires": ("netlist/1.0",)},
        {"upstream": ("netlist/1.0", "netlist/2.0")},
    ],
)
def test_upstream_package_has_one_role(declarations: dict[str, object]) -> None:
    with pytest.raises(InvalidPackage, match="upstream package 'netlist'"):
        type("Layout", (PackageRecipe,), declarations)


def _check_changed_lock(env: Sandbox, recipe: PackageRecipe) -> None:
    def change_lock(ctx: StageContext, directory: Path) -> StageResult:
        outputs = build_report(ctx, directory)
        ctx.lockfile.write_text("{}")
        return outputs

    ctx = env.catalog.context(recipe)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ReportRecipe, "stage", replace(REPORT, run=change_lock))
        with pytest.raises(Conflict, match="stage changed"):
            ctx.publish()
        with pytest.raises(Conflict, match=r"conan\.lock changed"):
            run_stage(env.catalog, recipe, publish=True)


def test_stage_identity_and_result_schema() -> None:
    assert ReportRecipe.stage is REPORT
    assert REPORT.result is Report
    with pytest.raises(InvalidPackage, match="Stage object"):
        type("Conflicting", (ReportRecipe,), {"stage": "another"})


def _report_record(version: str | None) -> Record:
    return Record(
        Ref("docs-report/1.0"),
        {"outputs": {"summary": "note.txt", "extra": "log.txt"}},
        stage="report",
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


class TypedDocument(PackageRecipe):
    stage = SOURCE


@pytest.mark.conan_remote
def test_typed_producer(catalog: Catalog, tmp_path: Path) -> None:
    source_recipe = tmp_path / "conanfile.py"
    (tmp_path / "input.txt").write_text("draft")
    source_recipe.write_text("""from tests.test_stage_runtime import TypedDocument

class Recipe(TypedDocument):
    name = "document"
    version = "1.0"
    artifacts = {"input.txt": "input.txt"}
""")
    published = catalog.context(
        locked_recipe(catalog, source_recipe), expected=StageContext
    ).publish()
    assert published.schema_version == "1.3"
    path = tmp_path / "consumer/conanfile.py"
    path.parent.mkdir()
    path.write_text("""from tests.fixture_stages import IdentityRecipe

class Recipe(IdentityRecipe):
    name = "reader"
    version = "1.0"
    requires = ("document/1.0",)
""")
    context = catalog.context(locked_recipe(catalog, path))
    typed = assert_type(context.dependencies.one(SourcePackage), SourcePackage)
    assert typed.file("input.txt").read_text() == "draft"
    assert context.graph.info(published.ref).schema_version == typed.published_schema_version


def test_generated_result_checks_files(catalog: Catalog, tmp_path: Path) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text("""from tests.test_stage_runtime import TypedDocument, SOURCE, StageResult
from dataclasses import replace

def build(ctx, folder):
    return StageResult({"source": folder / "missing.txt"})

class Recipe(TypedDocument):
    name = "document"
    version = "1.0"
    stage = replace(SOURCE, run=build)
""")
    recipe = locked_recipe(catalog, path)
    with pytest.raises(InvalidPackage, match=r"not a regular file.*missing.txt"):
        run_stage(catalog, recipe)


class GitDocument(SourcePackage):
    schema_version = "2.0"
    sources = GitSources()


GIT_SOURCE = Stage("source", GitDocument, StageContext)


def test_checkout_visibility_depends_on_the_result_contract(tmp_path: Path) -> None:
    record = Record(Ref("docs/1.0"), has_source=True, schema_version="2.0")
    checkout = record._with_contents(source=tmp_path, is_editable=True)

    class GeneratedDocument(Package):
        schema_version = "2.0"

    assert checkout.source == tmp_path
    assert GitDocument(checkout).sources == tmp_path
    assert not hasattr(GeneratedDocument(checkout), "sources")
    with pytest.raises(InvalidPackage, match="with_sources=True"):
        _ = GitDocument(record).sources
    with pytest.raises(InvalidPackage, match="Missing Git sources"):
        GitDocument(Record(Ref("docs/1.0"), schema_version="2.0"))


class GitRecipe(PackageRecipe):
    stage = GIT_SOURCE


@pytest.mark.conan_remote
def test_git_input_from_an_independently_named_package(catalog: Catalog, tmp_path: Path) -> None:
    project = git_repository(
        tmp_path / "sources",
        {
            "conanfile.py": """from tests.test_stage_runtime import GitRecipe

class Recipe(GitRecipe):
    name = "scripts"
    version = "1.0"
""",
            "run.tcl": "run",
        },
    )
    git_upstream(project, tmp_path / "origin.git")
    recipe = locked_recipe(catalog, project / "conanfile.py", commit=True)
    release = catalog.context(recipe).publish()
    path = tmp_path / "conanfile.py"
    path.write_text("""from tests.fixture_stages import IdentityRecipe
class Consumer(IdentityRecipe):
    name = "consumer"
    version = "2.1"
    requires = "scripts/1.0"
""")
    ctx = catalog.context(locked_recipe(catalog, path))
    dependency = ctx.dependencies.one(GitDocument)
    assert dependency.ref == release.ref
    assert dependency.sources is not None
    assert (dependency.sources / "run.tcl").read_text() == "run"


@pytest.mark.conan_remote
def test_group_queries_batch_git_sources_and_share_subgraph_cache(
    catalog: Catalog, tmp_path: Path
) -> None:
    for name in ("alpha", "beta"):
        project = git_repository(
            tmp_path / name,
            {
                "conanfile.py": f"""from tests.test_stage_runtime import GitRecipe
class Recipe(GitRecipe):
    name = "{name}"
    version = "1.0"
""",
                "label": name,
            },
        )
        git_upstream(project, tmp_path / f"{name}.git")
        catalog.context(locked_recipe(catalog, project / "conanfile.py", commit=True)).publish()

    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe
class Consumer(PackageRecipe):
    name = "consumer"
    version = "1.0"
    requires = ("beta/1.0", "alpha/1.0")
""")
    recipe = locked_recipe(catalog, path)
    for direct in (True, False):
        ctx = catalog.context(recipe)
        deps = ctx.dependencies
        with trace_operations() as trace:
            packages = deps.all(GitDocument) if direct else deps.topological()
            assert len(packages) == 2
            assert deps.all(GitDocument) == (deps["alpha"], deps["beta"])
            assert set(packages) == set(deps.topological())
            for package in deps.all(GitDocument):
                assert package.sources is not None
                assert (package.sources / "label").read_text() == package.ref.package_name
        assert trace.installs == 1
        with trace_operations() as repeat:
            view = ctx.graph.for_package(deps["alpha"].ref)
            (record,) = view.get(with_sources=True)
            assert record is ctx.graph.artifact(deps["alpha"].ref)
            assert record.source is not None
            with pytest.raises(InvalidPackage, match="Unknown reference"):
                view.info(deps["beta"].ref)
        assert not repeat.commands


@pytest.mark.conan_remote
def test_development_inputs_are_local_and_extend_the_lock(catalog: Catalog, tmp_path: Path) -> None:
    from vectra._internal.conan.lockfile import create_lockfile
    from vectra.api.errors import CatalogError

    def resource(name: str, version: str, generation: int = 1) -> Record:
        root = tmp_path / name
        root.mkdir(exist_ok=True)
        path = root / "conanfile.py"
        path.write_text(f"""from vectra.api.recipes import PackageRecipe
class Resource(PackageRecipe):
    name = "{name}"
    version = "{version}"
    payload = {generation}
    dev_requires = ("never-propagated/1.0",)
""")
        return catalog.context(locked_recipe(catalog, path)).publish()

    original = resource("blocks", "1.2")
    previous = resource("draft", "1.0")
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe
class Consumer(PackageRecipe):
    name = "manual"
    version = "2.0"
    requires = ("blocks/1.2",)
    upstream = ("draft/1.0",)
    dev_requires = ("drawings/3.0",)
""")
    recipe = locked_recipe(catalog, path)
    assert set(catalog.context(recipe).dependencies) == {"blocks"}
    release = catalog.context(recipe).publish()
    with pytest.raises(CatalogError, match="drawings"):
        _ = catalog.context(recipe, dev=True).dependencies
    assert resource("blocks", "1.2", 2).ref != original.ref
    diagrams = resource("drawings", "3.0")
    create_lockfile(catalog._client, path, dev=True)
    with trace_operations() as trace:
        dev = catalog.context(recipe, dev=True)
        assert dev.upstream["draft"].ref == previous.ref
        assert set(dev.dependencies) == {"blocks", "drawings"}
        assert dev.dependencies["blocks"].ref == original.ref
        assert dev.dependencies["drawings"].ref == diagrams.ref
        assert dev.dependencies.is_ancestor(original.ref, dev.ref)
        assert dev.dependencies["blocks"] is dev.dependencies["blocks"]
    assert sum(cmd[:2] == ("graph", "info") for cmd in trace.commands) == 1
    with pytest.raises(InvalidPackage, match="development context"):
        dev.publish()
    assert catalog.context(recipe).publish().ref == release.ref
    published = catalog.context(release.ref)
    assert set(published.dependencies) == {"blocks"}
    assert published.upstream["draft"].ref == previous.ref
    assert published.dependencies["blocks"].ref == original.ref
