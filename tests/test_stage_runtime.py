"""Exercise the public stage runtime without importing the example flow."""

from pathlib import Path

import pytest
from typing_extensions import assert_type

from tests.fixture_git import git_repository, git_upstream
from tests.fixture_stages import IdentityPackage
from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.packages.metadata import InterfaceData
from vectra.api.catalog import Catalog, Graph
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import Record, Ref
from vectra.api.runtime import (
    Artifact,
    Context,
    GitSources,
    Interface,
    Package,
    Result,
)
from vectra.testing import LocalServer


class DocumentContext(Context):
    pass


class ReportFile:
    SUMMARY = "summary"
    ARCHIVE = "archive"


class Report(Interface):
    id = "test.report"
    version = "1.0"
    summary = Artifact()
    archive = Artifact(external=True)


def build_report(ctx: Context, directory: Path) -> Result:
    source = ctx.dependencies["docs"].files["input.txt"]
    summary = directory / "result.txt"
    summary.write_text(source.read_text().upper())
    return Result(
        {
            ReportFile.SUMMARY: summary,
            ReportFile.ARCHIVE: ctx.recipe_dir / "nfs/result.txt",
        }
    )


class Document(PackageRecipe):
    result = IdentityPackage


class ReportRecipe(PackageRecipe):
    result = Report
    transform = staticmethod(build_report)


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
    release = env.catalog.prepare(
        locked_recipe(env.catalog, source_recipe), expected=Context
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

    local = env.catalog.prepare(recipe).run()
    assert isinstance(local, Result)
    assert local.outputs[ReportFile.SUMMARY].is_relative_to(tmp_path / ".build")
    assert local.outputs[ReportFile.SUMMARY].read_text() == "DRAFT"

    with trace_operations() as trace:
        published = env.new_catalog().prepare(recipe).run_and_publish()
    # The report reads the source but never opens the private tools archive.
    assert trace.package_downloads == 1
    assert isinstance(published, Record)
    report = Report(env.new_catalog().get(published.ref))
    assert env.catalog.context(published.ref).dependencies["docs"].ref == release.ref
    assert report.ref == published.ref
    assert report.has_output(ReportFile.ARCHIVE)
    assert report.published_version == published.interfaces["test.report"].version == "1.0"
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
        catalog.prepare(recipe, expected=DocumentContext)
    assert not trace.commands
    ctx = catalog.prepare(recipe).context
    inputs = ctx.dependencies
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


def _publish_tools(env: Sandbox, tmp_path: Path) -> Record:
    base = tmp_path / "base/conanfile.py"
    base.parent.mkdir()
    base.write_text("""from tests.test_stage_runtime import Document
class Base(Document):
    name = "base"
    version = "1.0"
""")
    env.catalog.prepare(locked_recipe(env.catalog, base)).publish()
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
    return env.catalog.prepare(locked_recipe(env.catalog, tools)).publish()


def _check_changed_lock(env: Sandbox, recipe: PackageRecipe) -> None:
    def change_lock(ctx: Context, directory: Path) -> Result:
        outputs = build_report(ctx, directory)
        recipe.lockfile.write_text("{}")
        return outputs

    execution = env.catalog.prepare(recipe)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ReportRecipe, "transform", staticmethod(change_lock))
        with pytest.raises(Conflict, match="recipe changed"):
            execution.publish()
        with pytest.raises(Conflict, match=r"conan\.lock changed"):
            env.catalog.prepare(recipe).run_and_publish()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("result", Record, "requires a Package subclass"),
        ("context_type", Package, "requires a Context subclass"),
        ("context", Context, "Conan reserves context"),
        ("transform", "tool", "callable transform"),
    ],
)
def test_invalid_recipe_contract(field: str, value: object, message: str) -> None:
    with pytest.raises(InvalidPackage, match=message):
        type("Conflicting", (ReportRecipe,), {field: value})


def _report_record(version: str | None) -> Record:
    return Record(
        Ref("docs-report/1.0"),
        interfaces={
            "test.report": InterfaceData(
                version=version or "", artifacts={"summary": "note.txt", "extra": "log.txt"}
            )
        },
        file_names=("note.txt", "log.txt"),
    )


def test_minor_versions_are_compatible_in_both_directions() -> None:
    class ExtendedReport(Report):
        id = "test.report"
        version = "1.10"

    for consumer, version in ((ExtendedReport, "1.0"), (Report, "1.10")):
        report = consumer(_report_record(version))
        assert report.published_version == version
        assert report.has_output(ReportFile.SUMMARY)
        assert not report.has_output(ReportFile.ARCHIVE)
        with pytest.raises(InvalidPackage, match="does not provide archive"):
            report.file(ReportFile.ARCHIVE)


@pytest.mark.parametrize("version", [None, "1", "2.0.0", "1.x", "-1.0"])
def test_result_requires_explicit_major_and_minor(version: str | None) -> None:
    with pytest.raises(InvalidPackage, match=r"interface version.*docs-report/1\.0"):
        Report(_report_record(version))


@pytest.mark.parametrize("schema_id", [None, "", "flow name"])
def test_typed_records_require_schema_id(schema_id: str | None) -> None:
    with pytest.raises(InvalidPackage, match="interface ID"):
        Record(Ref("docs-report/1.0"), interfaces={schema_id or "": InterfaceData(version="1.0")})


def test_concrete_reader_must_choose_its_format() -> None:
    class Unspecified(Report):
        pass

    with pytest.raises(InvalidPackage, match="Missing interface ID for Unspecified"):
        Unspecified(_report_record("1.0"))


def test_new_major_rejects_an_older_result() -> None:
    class ReportV2(Report):
        id = "test.report"
        version = "2.0"

    with pytest.raises(InvalidPackage, match=r"published 1\.5.*ReportV2 expects 2\.0"):
        ReportV2(_report_record("1.5"))


def test_schema_is_declared_on_the_result_class() -> None:
    with pytest.raises(InvalidPackage, match="Missing interface version"):

        class Missing(Interface):
            id = "test.missing"
            pass

        class MissingRecipe(PackageRecipe):
            result = Missing

    with pytest.raises(InvalidPackage, match="result package only"):

        class Duplicate(ReportRecipe):
            schema_version = "1.0"


def test_stage_roles_are_strings(tmp_path: Path) -> None:
    from enum import Enum

    class Role(str, Enum):
        SUMMARY = "summary"

    generic = Package(_report_record("1.0"))
    assert generic.has_output("summary") and generic.has_output("note.txt")
    assert Report(_report_record("1.0")).has_output(Role.SUMMARY)
    assert Report(_report_record("1.0")).has_output("summary")
    with pytest.raises(InvalidPackage, match="non-empty string"):
        Result({"": tmp_path})


class SourcePackage(Interface):
    id = "test.source"
    version = "1.3"


class TypedDocument(PackageRecipe):
    result = SourcePackage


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
    published = catalog.prepare(locked_recipe(catalog, source_recipe)).publish()
    assert published.interfaces["test.source"].version == "1.3"
    path = tmp_path / "consumer/conanfile.py"
    path.parent.mkdir()
    path.write_text("""from tests.fixture_stages import IdentityRecipe

class Recipe(IdentityRecipe):
    name = "reader"
    version = "1.0"
    requires = ("document/1.0",)
""")
    context = catalog.prepare(locked_recipe(catalog, path)).context
    typed = assert_type(context.dependencies.one(SourcePackage), SourcePackage)
    assert typed.file("input.txt").read_text() == "draft"
    assert published.interfaces["test.source"].version == typed.published_version


@pytest.mark.parametrize(
    ("output", "error"),
    [
        ('Result({"source": folder / "missing.txt"})', r"not a regular file.*missing.txt"),
        ("None", "requires a Result, got NoneType"),
    ],
)
def test_generated_result_checks_files(
    catalog: Catalog, tmp_path: Path, output: str, error: str
) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text(f"""from tests.test_stage_runtime import TypedDocument, Result

def build(ctx, folder):
    return {output}

class Recipe(TypedDocument):
    name = "document"
    version = "1.0"
    transform = staticmethod(build)
""")
    recipe = locked_recipe(catalog, path)
    with pytest.raises(InvalidPackage, match=error):
        catalog.prepare(recipe).run()


class GitDocument(SourcePackage):
    id = "test.git"
    version = "2.0"
    sources = GitSources()


def test_checkout_visibility_depends_on_the_result_contract(tmp_path: Path) -> None:
    record = Record(
        Ref("docs/1.0"),
        has_source=True,
        is_editable=True,
        interfaces={"test.git": InterfaceData(version="2.0")},
    )
    checkout = record._with_contents(source=tmp_path)

    class GeneratedDocument(Interface):
        id = "test.git"
        version = "2.0"

    assert checkout.source == tmp_path
    assert GitDocument(checkout).sources == tmp_path
    assert not hasattr(GeneratedDocument(checkout), "sources")
    with pytest.raises(InvalidPackage, match="with_sources=True"):
        _ = GitDocument(record).sources
    with pytest.raises(InvalidPackage, match="Missing Git sources"):
        GitDocument(Record(Ref("docs/1.0"), interfaces={"test.git": InterfaceData(version="2.0")}))


class GitRecipe(PackageRecipe):
    result = GitDocument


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
    release = catalog.prepare(recipe).publish()
    path = tmp_path / "conanfile.py"
    path.write_text("""from tests.fixture_stages import IdentityRecipe
class Consumer(IdentityRecipe):
    name = "consumer"
    version = "2.1"
    requires = "scripts/1.0"
""")
    ctx = catalog.prepare(locked_recipe(catalog, path)).context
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
        catalog.prepare(locked_recipe(catalog, project / "conanfile.py", commit=True)).publish()

    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe
class Consumer(PackageRecipe):
    name = "consumer"
    version = "1.0"
    requires = ("beta/1.0", "alpha/1.0")
""")
    recipe = locked_recipe(catalog, path)
    for query in ("all", "direct", "topological"):
        ctx = catalog.prepare(recipe).context
        deps = ctx.dependencies
        with trace_operations() as trace:
            assert len(deps.direct(metadata_only=True, interface=GitDocument)) == 2
            assert not trace.commands and not trace.source_clones
            if query == "all":
                assert len(deps.all(GitDocument)) == 2
            elif query == "direct":
                assert len(deps.direct(interface=GitDocument)) == 2
            else:
                assert len(deps.topological(interface=GitDocument)) == 2
            assert [item.ref for item in deps.all(GitDocument)] == [
                deps["alpha"].ref,
                deps["beta"].ref,
            ]
            assert set(deps.all(GitDocument)) == set(deps.topological(interface=GitDocument))
            assert all(type(item) is Package for item in deps.topological())
            for package in deps.all(GitDocument):
                assert package.sources is not None
                assert (package.sources / "label").read_text() == package.ref.package_name
        assert trace.materializations == 1
        with trace_operations() as repeat:
            metadata = deps.topological(metadata_only=True, interface=GitDocument)
            assert all(item.has_source and isinstance(item, GitDocument) for item in metadata)
            with pytest.raises(InvalidPackage, match="with_sources=True"):
                assert isinstance(metadata[0], GitDocument)
                _ = metadata[0].sources
            graph = Graph.from_context(ctx)
            view = graph.for_package(deps["alpha"].ref)
            (record,) = view.get(with_sources=True)
            assert deps["alpha"].interface(GitDocument).sources == record.source
            assert record is graph.artifact(deps["alpha"].ref)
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
        path.write_text(f"""from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Package
class Resource(PackageRecipe):
    name = "{name}"
    version = "{version}"
    payload = {generation}

    @classmethod
    def resolve_inputs(cls):
        yield Input("never-propagated/1.0", Package, "dev")
""")
        return catalog.prepare(locked_recipe(catalog, path)).publish()

    original = resource("blocks", "1.2")
    previous = resource("draft", "1.0")
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Package
class Consumer(PackageRecipe):
    name = "manual"
    version = "2.0"
    @classmethod
    def resolve_inputs(cls):
        yield Input("blocks/1.2", Package, "runtime")
        yield Input("draft/1.0", Package, "build")
        yield Input("drawings/3.0", Package, "dev")
""")
    recipe = locked_recipe(catalog, path)
    assert set(catalog.prepare(recipe).context.dependencies) == {"blocks"}
    release = catalog.prepare(recipe).publish()
    with pytest.raises(CatalogError, match="drawings"):
        _ = catalog.prepare(recipe, dev=True).context.dependencies
    assert resource("blocks", "1.2", 2).ref != original.ref
    diagrams = resource("drawings", "3.0")
    create_lockfile(catalog._client, path, dev=True)
    with trace_operations() as trace:
        execution = catalog.prepare(recipe, dev=True)
        dev = execution.context
        assert dev.build_inputs["draft"].ref == previous.ref
        assert set(dev.dependencies) == {"blocks"}
        assert set(dev.dev_inputs) == {"drawings"}
        assert dev.dependencies["blocks"].ref == original.ref
        assert dev.dev_inputs["drawings"].ref == diagrams.ref
        assert (
            dev.dev_inputs.direct() == dev.dev_inputs.topological() == (dev.dev_inputs["drawings"],)
        )
        with pytest.raises(InvalidPackage, match="direct build input"):
            dev.build_inputs.subgraph(dev.dev_inputs["drawings"])
        assert dev.dependencies["blocks"] is dev.dependencies["blocks"]
    assert sum(cmd[:2] == ("graph", "info") for cmd in trace.commands) == 1
    with pytest.raises(InvalidPackage, match="development context"):
        execution.publish()
    assert catalog.prepare(recipe).publish().ref == release.ref
    published = catalog.context(release.ref)
    assert set(published.dependencies) == {"blocks"}
    assert published.built_from(release.ref, previous.ref)
    assert not published.build_inputs and not published.dev_inputs
    assert published.dependencies["blocks"].ref == original.ref


def _check_published_inputs(consumer: Context, tools: Ref) -> None:
    assert consumer.built_from(consumer.ref, tools)
    assert consumer.built_from(consumer.ref, tools.without_revision())
    history = consumer.build_dependencies(consumer.ref)
    assert tuple(history) == ("tools",)
    assert [p.ref for p in history.all(IdentityPackage)] == [tools]
    assert [p.ref for p in history.topological()] == [tools]
    assert not history.group("scripts")


@pytest.mark.conan_remote
def test_scoped_inputs_share_a_graph_and_publish_only_runtime(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    tools = _publish_tools(env, tmp_path)
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import Input, PackageRecipe
from tests.fixture_stages import IdentityPackage

class Recipe(PackageRecipe):
    name = "layout"
    version = "1.0"

    @classmethod
    def resolve_inputs(cls):
        yield Input("tools/1.0", IdentityPackage, "build")
        yield Input("base/1.0", IdentityPackage, "runtime")
        yield Input("editor/1.0", IdentityPackage, "dev")
""")
    recipe = locked_recipe(env.catalog, path)
    assert "tools/1.0#" in recipe.lockfile.read_text()
    assert "editor" not in recipe.lockfile.read_text()
    with trace_operations() as trace:
        run = env.catalog.prepare(recipe)
        ctx = run.context
        assert not ctx.dev_inputs
        assert ctx.dev_inputs.direct() == ()
        assert tuple(ctx.dependencies) == ("base",)
        assert tuple(ctx.build_inputs) == ("tools",)
        with pytest.raises(InvalidPackage, match="working recipe"):
            ctx.build_dependencies(ctx.ref)
        assert [p.ref for p in ctx.build_inputs.direct(metadata_only=True)] == [tools.ref]
        assert trace.package_downloads == 0
        assert trace.installs == 0
        assert ctx.build_inputs.one(IdentityPackage).ref == tools.ref
        assert ctx.build_inputs.all(IdentityPackage) == (ctx.build_inputs["tools"],)
        assert assert_type(ctx.build_inputs.direct(), tuple[Package, ...]) == (
            ctx.build_inputs["tools"],
        )
        with pytest.raises(InvalidPackage, match="Direct build inputs"):
            ctx.build_inputs.one(IdentityPackage, name="base")
        assert [p.ref.package_name for p in ctx.build_inputs.topological()] == ["base", "tools"]
        assert ctx.dependencies.topological() == (ctx.dependencies.one(IdentityPackage),)
        tools_deps = ctx.build_inputs.subgraph(ctx.build_inputs["tools"])
        assert tools_deps.direct() == (tools_deps["base"],)
        assert tools_deps["base"].ref == ctx.dependencies["base"].ref
        assert tuple(tools_deps) == ("base",)
        assert sum(cmd[:2] == ("graph", "info") for cmd in trace.commands) == 1
    release = run.publish()
    reader = Catalog(conan_server.configure(tmp_path / "consumer"))
    with trace_operations() as trace:
        consumer = reader.context(release.ref)
        assert tuple(consumer.dependencies) == ("base",)
        assert not consumer.build_inputs and not consumer.dev_inputs
        _check_published_inputs(consumer, tools.ref)
        assert trace.recipe_downloads == 3
        assert trace.installs == trace.package_downloads == 0


@pytest.mark.conan_remote
def test_build_history_checks_selected_package_id(catalog: Catalog, tmp_path: Path) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe
class Library(PackageRecipe):
    name = "cells"
    version = "1.0"
    options = {"tracks": ["7", "9"]}
    default_options = {"tracks": "7"}
""")
    library = catalog.prepare(locked_recipe(catalog, path)).publish()
    profile = catalog._client.home / "profiles/default"
    original = profile.read_text()
    profile.write_text(original + "\n[options]\ncells/*:tracks=9\n")
    try:
        alternative = catalog.prepare(locked_recipe(catalog, path)).publish()
    finally:
        profile.write_text(original)
    seven, nine = Package(library), Package(alternative)
    assert seven.ref == nine.ref and seven.package_id != nine.package_id
    path.write_text("""from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Package
class Design(PackageRecipe):
    name = "design"
    version = "1.0"
    @classmethod
    def resolve_inputs(cls):
        yield Input("cells/1.0", Package, "build")
""")
    design = catalog.prepare(locked_recipe(catalog, path)).publish()
    outside = catalog.context(design.ref)
    with pytest.raises(InvalidPackage, match="package ID"):
        outside.built_from(design.ref, Package(catalog.info(seven.ref)))
    assert outside.built_from(design.ref, seven.ref)
    assert outside.build_dependencies(design.ref)["cells"].package_id == seven.package_id
    with pytest.raises(InvalidPackage, match="different package ID"):
        outside.build_dependencies(design.ref).subgraph(nine)
    for direct in (True, False):
        assert outside.built_from(design.ref, seven, direct=direct)
        assert not outside.built_from(design.ref, nine, direct=direct)
    for tracks in ("7", "9"):
        path.write_text(f"""from vectra.api.recipes import PackageRecipe
class Consumer(PackageRecipe):
    name = "chip"
    version = "1.0"
    requires = ("design/1.0", "cells/1.0")
    default_options = {{"cells/*:tracks": "{tracks}"}}
""")
        if tracks == "9":
            with pytest.raises(InvalidPackage, match="Missing Conan binary for design"):
                _ = catalog.prepare(locked_recipe(catalog, path)).context.dependencies
            continue
        outside = catalog.prepare(locked_recipe(catalog, path)).context
        assert outside.built_from(design.ref, library.ref)
        assert outside.built_from(design.ref, seven)
        assert not outside.built_from(design.ref, nine)
        assert not outside.built_from(design.ref, Ref("cells/1.0#other"))


@pytest.mark.conan_remote
def test_input_type_checked_before_tools_or_downloads(catalog: Catalog, tmp_path: Path) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe
class Plain(PackageRecipe):
    name = "plain"
    version = "1.0"
""")
    catalog.prepare(locked_recipe(catalog, path)).publish()
    path.write_text("""from vectra.api.recipes import Input, PackageRecipe
from tests.fixture_stages import IdentityPackage
class Consumer(PackageRecipe):
    name = "chip"
    version = "1.0"
    @classmethod
    def resolve_inputs(cls):
        yield Input("plain/1.0", IdentityPackage, "build")
""")
    recipe = locked_recipe(catalog, path)
    with (
        trace_operations() as trace,
        pytest.raises(
            InvalidPackage, match=r"expects IdentityPackage for build input plain/1\.0.*got Package"
        ),
    ):
        catalog.prepare(recipe)
    assert trace.installs == 0


def test_typed_inputs_reject_ambiguous_names_and_mixed_declarations() -> None:
    from vectra.api.recipes import Input

    first = Input("chip/1.0", Package, "runtime")
    other = Input("chip/2.0", Package, "build")
    with pytest.raises(InvalidPackage, match="only once"):
        type("Bad", (PackageRecipe,), {"resolve_inputs": classmethod(lambda _cls: (first, other))})
    with pytest.raises(InvalidPackage, match="separately"):
        type(
            "Bad",
            (PackageRecipe,),
            {"resolve_inputs": classmethod(lambda _cls: (first,)), "requires": "other/1.0"},
        )


@pytest.mark.parametrize("field", ["upstream", "dev_requires"])
def test_removed_fields_cannot_silently_drop_dependencies(field: str) -> None:
    with pytest.raises(InvalidPackage, match="resolve_inputs"):
        type("Bad", (PackageRecipe,), {field: ("missing/1.0",)})
