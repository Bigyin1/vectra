"""Different recipes can share one transformation and result type."""

from dataclasses import dataclass
from pathlib import Path

import pytest
from pydantic import BaseModel, Field, JsonValue
from typing_extensions import assert_type

from tests.fixture_git import git_repository
from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from vectra._internal.packages.metadata import InterfaceData
from vectra.api.catalog import Catalog, Graph
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.package import _ResultLayout
from vectra.api.recipes import PackageRecipe, Transformation
from vectra.api.records import Record, Ref
from vectra.api.runtime import (
    Artifact,
    Context,
    GitSources,
    Interface,
    Metadata,
    Package,
    Result,
)
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer


class Document(Interface):
    id = "test.document"
    version = "1.0"
    text = Artifact()
    pages = Metadata(int)


class TextView(Interface):
    id = "test.document"
    version = "1.2"
    body = Artifact("text")


def test_package_fields_cannot_hide_reader_api_or_inherited_fields() -> None:
    with pytest.raises(InvalidPackage, match=r"Reserved package field Unsafe\.files"):
        type("Unsafe", (Interface,), {"files": Artifact()})
    with pytest.raises(InvalidPackage, match=r"Reserved package field Unsafe\.package_id"):
        type("Unsafe", (Interface,), {"package_id": Metadata(str)})
    with pytest.raises(InvalidPackage, match=r"Cannot shadow inherited field Broken\.text"):
        type("Broken", (Document,), {"text": None})


class Indexed(Document):
    id = "test.indexed"
    version = "1.0"
    index = Artifact()
    format = Metadata(str)


@dataclass(frozen=True)
class RenderContext(Context):
    title: str = "Draft"


def render(ctx: RenderContext, directory: Path) -> Result:
    output = directory / "document.txt"
    output.write_text(ctx.title)
    return Document.create(text=output, pages=1)


class CopyContext(RenderContext):
    def validate_inputs(self) -> None:
        if not self.dependencies.one(Document).has_output("text"):
            raise InvalidPackage("Expected a text document")


class Owner(PackageRecipe):
    result = Document
    transform = Transformation(RenderContext, render)


def test_transformation_requires_compatible_context() -> None:
    assert Owner.context_type is RenderContext

    class Specialized(Owner):
        context_type = CopyContext

    assert Specialized.context_type is CopyContext
    with pytest.raises(InvalidPackage, match="requires RenderContext, got Context"):
        type("Wrong", (Owner,), {"context_type": Context})
    with pytest.raises(InvalidPackage, match="requires RenderContext, got Context"):
        type("Wrong", (PackageRecipe,), {"transform": Owner.transform, "context_type": Context})
    with pytest.raises(InvalidPackage, match="callable tool"):
        Transformation(RenderContext, None)  # type: ignore[arg-type]  # Invalid user declaration.


def _recipe(root: Path, folder: str, text: str) -> Path:
    path = root / folder / "conanfile.py"
    path.parent.mkdir(parents=True)
    path.write_text(text)
    return path


_PROJECT = """from tests.test_stage_context import Owner

class Project(Owner):
    name = "book"
    version = "1.0"
    options = {"style": ["plain", "bold"]}
    default_options = {"style": "bold"}
"""
_COPY = """from tests.test_stage_context import Owner, CopyContext

class Copy(Owner):
    name = "book-copy"
    version = "1.0"
    context_type = CopyContext
    requires = ("book/1.0",)
    options = {"color": [True, False]}
    default_options = {"color": True}
"""
_CHECK = """from tests.test_stage_context import Document, TextView
from vectra.api.recipes import Input, PackageRecipe

class Check(PackageRecipe):
    name = "book-check"
    version = "1.0"
    result = Document

    @classmethod
    def resolve_inputs(cls):
        yield Input("book-copy/1.0", TextView, "build")
"""


@pytest.mark.conan_remote
def test_same_stage_api_for_both_roles(catalog: Catalog, tmp_path: Path) -> None:
    project = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    execution = catalog.prepare(project, expected=RenderContext, title="First edition")
    ctx = execution.context
    assert isinstance(project, PackageRecipe) and project.result is Document
    assert_type(ctx, RenderContext)
    assert ctx.ref == Ref("book/1.0")
    assert not ctx.dependencies
    assert ctx.recipe_dir == tmp_path / "project"
    assert ctx.options == {"style": "bold"}
    assert Graph.from_context(ctx).reader(ctx.ref) is Document
    result = assert_type(execution.run(), Result)
    assert result.outputs["text"].read_text() == "First edition"
    other = catalog.prepare(project, expected=RenderContext)
    with pytest.raises(InvalidPackage, match="execution that ran"):
        other.publish(result)
    published = execution.publish(result)
    assert assert_type(Document(published).pages, int) == 1
    assert assert_type(Document(published).text, Path).read_text() == "First edition"

    recipe = locked_recipe(catalog, _recipe(tmp_path, "copy", _COPY))
    copy = catalog.prepare(recipe, expected=RenderContext, title="Reprint")
    assert type(copy.context) is CopyContext
    assert recipe.result is Document
    assert type(recipe).transform is Owner.transform
    assert Owner.transform.run is render
    assert copy.context.ref == Ref("book-copy/1.0")
    assert copy.context.options == {"color": "True"}
    assert copy.context.dependencies.one(Document).file("text").read_text() == "First edition"
    with pytest.raises(InvalidPackage, match="execution that ran"):
        copy.publish(result)
    with pytest.raises(InvalidPackage, match="prepared result"):
        copy.publish()
    release = copy.publish(copy.run())
    assert Document(release).file("text").read_text() == "Reprint"


@pytest.mark.conan_remote
def test_subgraph_preserves_reader_for_shared_dependency(catalog: Catalog, tmp_path: Path) -> None:
    project = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    book = catalog.prepare(project).run_and_publish()
    copy = locked_recipe(catalog, _recipe(tmp_path, "copy", _COPY))
    catalog.prepare(copy).run_and_publish()

    check = _CHECK + '        yield Input("book/1.0", TextView, "runtime")\n'
    recipe = locked_recipe(catalog, _recipe(tmp_path, "check", check))
    ctx = catalog.prepare(recipe).context
    assert isinstance(ctx.dependencies["book"], TextView)
    with trace_operations() as trace:
        subtree = ctx.build_inputs.subgraph(ctx.build_inputs["book-copy"])
        original = subtree["book"]
        assert original.ref == book.ref
        assert isinstance(original, TextView)
        assert not subtree.all(TextView, declared_only=True)
        assert ctx.dependencies.one(TextView, declared_only=True).ref == book.ref
    assert not trace.commands


@pytest.mark.conan_remote
def test_recipe_publishes_only_validated_outputs(catalog: Catalog, tmp_path: Path) -> None:
    recipe = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    execution = catalog.prepare(recipe, expected=Context)
    with pytest.raises(InvalidPackage, match="prepared result"):
        execution.publish()
    result = execution.run()
    with pytest.raises(InvalidPackage, match="Conflicting artifact paths"):
        execution.publish(
            Result(
                {"text": result.outputs["text"], "text/document.txt": result.outputs["text"]},
                {"pages": 1},
            )
        )
    with pytest.raises(InvalidPackage, match="missing metadata"):
        execution.publish(Result(result.outputs))
    with pytest.raises(InvalidPackage, match="requires int"):
        execution.publish(Result(result.outputs, {"pages": True}))
    record = assert_type(catalog.prepare(recipe).run_and_publish(), Record)
    assert Document(record).file("text").read_text() == "Draft"
    recipe.lockfile.write_text("{}")
    with pytest.raises(Conflict, match="changed during the run"):
        execution.publish(result)


@pytest.mark.conan_remote
def test_independent_readers_share_downloads(conan_server: LocalServer, tmp_path: Path) -> None:
    producer = Catalog(conan_server.configure(tmp_path / "producer"))
    recipe = locked_recipe(producer, _recipe(tmp_path, "project", _PROJECT))
    release = producer.prepare(recipe).run_and_publish()
    consumer = Catalog(conan_server.configure(tmp_path / "consumer"))
    check = _recipe(tmp_path, "check", _CHECK.replace("book-copy/", "book/"))
    ctx = consumer.prepare(locked_recipe(consumer, check)).context

    with trace_operations() as trace:
        inputs = ctx.build_inputs
        (metadata,) = assert_type(
            inputs.topological(
                metadata_only=True,
            ),
            tuple[Package, ...],
        )
        assert isinstance(metadata, TextView)
        assert metadata.id == next(iter(release.interfaces)) == "test.document"
        assert metadata.published_version == "1.0"
        assert not metadata.files and metadata.has_output("text")
        assert inputs.topological(interface=Document, metadata_only=True)[0].ref == release.ref
        assert not inputs.all(Indexed)
        assert trace.package_downloads == 0
        view = assert_type(inputs.one(TextView), TextView)
        assert view is inputs["book"] is inputs.all(TextView)[0]
        assert view.ref == release.ref and view.has_output("text")
        assert view.package_id and not view.is_editable
        assert trace.package_downloads == 0
        assert view is inputs.topological()[0]
        assert view.body.read_text() == "Draft"
        original = inputs.one(Document, name="book")
        assert original.text == view.body and original.pages == 1
        assert assert_type(inputs.all(TextView), tuple[TextView, ...]) == (view,)
        assert Graph.from_context(ctx).for_package(original).reader(original.ref) is Document
        assert Graph.from_context(ctx).reader(original.ref) is TextView
        assert inputs.all(Document) == (original,)
        assert trace.package_downloads == 1

    with pytest.raises(InvalidPackage, match="Expected Document, got TextView"):
        producer.prepare(recipe).publish(TextView.create(body=view.body))


@pytest.mark.conan_remote
def test_reader_checks_published_format_before_download(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipe = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    catalog.prepare(recipe).run_and_publish()
    check = _recipe(tmp_path, "check", _CHECK.replace("book-copy/", "book/"))
    consumer = locked_recipe(catalog, check)
    # The installed producer has advanced. The stored 1.x format is still readable.
    monkeypatch.setattr(Document, "version", "2.0")
    with trace_operations() as trace:
        deps = catalog.prepare(consumer).context.build_inputs
        assert isinstance(deps.topological(metadata_only=True)[0], TextView)
        with pytest.raises(InvalidPackage, match="Document expects 2"):
            deps.all(Document)
        monkeypatch.setattr(TextView, "id", "test.other")
        with pytest.raises(InvalidPackage, match=r"test\.document.*test\.other"):
            catalog.prepare(consumer)
        monkeypatch.setattr(TextView, "id", "test.document")
        monkeypatch.setattr(TextView, "version", "3.0")
        with pytest.raises(InvalidPackage, match="TextView expects 3"):
            catalog.prepare(consumer)
        assert trace.installs == trace.package_downloads == 0


def test_optional_checkout_does_not_hide_required_git_sources() -> None:
    class Both(Interface):
        id = "test.checkouts"
        version = "1.0"
        sources = GitSources()
        extra = GitSources(optional=True)

    record = Record(Ref("files/1.0"), interfaces={Both.id: InterfaceData(version="1.0")})
    with pytest.raises(InvalidPackage, match="Missing Git sources"):
        Both(record)


def test_inherited_result_fields(tmp_path: Path) -> None:
    with pytest.raises(InvalidPackage, match="missing metadata"):
        Indexed.create(text=tmp_path, index=tmp_path, pages=1)
    result = Indexed.create(text=tmp_path, index=tmp_path, pages=1, format="md")
    assert result.outputs.keys() == {"text", "index"}
    assert Document.create(text=tmp_path, pages=1).outputs.keys() == {"text"}
    with pytest.raises(InvalidPackage, match="inherited artifact"):

        class Renamed(Document):
            text = Artifact("renamed")

    with pytest.raises(InvalidPackage, match="Invalid metadata declaration"):

        class Broken(Document):
            pages = Metadata(str)  # type: ignore[assignment]  # Intentional incompatible override.

    with pytest.raises(InvalidPackage, match="missing outputs: text"):
        _ResultLayout(Indexed)._validate_outputs("index", {"index": tmp_path}, {}, frozenset())


@pytest.mark.conan_remote
def test_workspace_chain(catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = Workspace(catalog, tmp_path / "work/conanws.yml")
    source = _recipe(tmp_path, "source", _PROJECT + '    artifacts = {"text": "source.txt"}\n')
    copy = _recipe(tmp_path, "copy", _COPY + '    artifacts = {"text": "copy.txt"}\n')
    (source.parent / "source.txt").write_text("first")
    (copy.parent / "copy.txt").write_text("second")
    for path in (source, copy):
        workspace.add(path.parent)
    monkeypatch.chdir(workspace.path.parent)
    check = _recipe(tmp_path, "check", _CHECK)
    check.with_name("conan.lock").write_text(
        '{"version":"0.5","requires":["book-copy/1.0","book/1.0"]}'
    )
    execution = catalog.prepare(catalog.read_recipe(check), expected=Context)
    ctx = execution.context
    assert ctx.ref == Ref("book-check/1.0")
    assert ctx.build_inputs.one(Document).file("text").read_text() == "second"
    assert ctx.build_inputs["book-copy"] is ctx.build_inputs.one(TextView)
    assert ctx.build_inputs.one(TextView).body.read_text() == "second"
    assert not ctx.dependencies
    with pytest.raises(InvalidPackage, match="without recipe revisions"):
        execution.publish(Result({"text": check}, {"pages": 1}))


def test_checkout_root_in_workspace(tmp_path: Path) -> None:
    class Scripts(Interface):
        id = "test.scripts"
        version = "1.0"
        sources = GitSources()

    root = git_repository(tmp_path / "repo", {"stage/run.tcl": "", "shared/setup.tcl": ""})
    editable = Record(
        Ref("tools/1.0"),
        has_source=True,
        is_editable=True,
        interfaces={"test.scripts": InterfaceData(version="1.0")},
    )
    record = editable._with_contents(source=root / "stage")
    assert Scripts(record).sources == root


@pytest.mark.conan_remote
def test_declared_stage_outputs_need_no_transformation(catalog: Catalog, tmp_path: Path) -> None:
    project = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    catalog.prepare(project).run_and_publish()
    path = _recipe(
        tmp_path,
        "copy",
        _COPY
        + """    transform = None
    artifacts = {"text": "source.txt"}
    payload = {"pages": 2}
""",
    )
    (path.parent / "source.txt").write_text("prepared")
    copy = catalog.prepare(locked_recipe(catalog, path), expected=Context)
    with pytest.raises(InvalidPackage, match="no transformation"):
        copy.run()
    release = Document(copy.publish())
    assert release.file("text").read_text() == "prepared"
    assert release.pages == 2


class NamedFiles(Interface):
    id = "test.named-files"
    version = "1.0"


@pytest.mark.conan_remote
def test_named_files_check_result_type(catalog: Catalog, tmp_path: Path) -> None:
    project = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    catalog.prepare(project).run_and_publish()
    path = _recipe(
        tmp_path,
        "copy",
        _COPY
        + """    from tests.test_stage_context import NamedFiles
    result = NamedFiles
""",
    )
    recipe = locked_recipe(catalog, path)
    copy = catalog.prepare(recipe, expected=RenderContext, title="Named files")
    with pytest.raises(InvalidPackage, match="Expected NamedFiles"):
        copy.run()
    named = NamedFiles(copy.publish(Result({"text": path}, {"pages": 1})))
    assert named.file("text").read_text() == path.read_text()
    assert named.payload == {"pages": 1}

    path = _recipe(
        tmp_path,
        "invalid",
        _COPY
        + """    from tests.test_stage_context import RenderContext
    class Reject(RenderContext):
        def validate_inputs(self):
            from vectra.api.errors import InvalidPackage
            raise InvalidPackage(f"Rejected input {self.dependencies['book'].ref}")
    context_type = Reject
""",
    )
    invalid = locked_recipe(catalog, path)
    with pytest.raises(InvalidPackage, match=r"Rejected input book/1\.0"):
        catalog.prepare(invalid)


def test_declarative_result_contract(tmp_path: Path) -> None:
    class Summary(Interface):
        id = "test.summary"
        version = "1.1"
        source = Artifact("source-file", external=True)
        passed = Metadata(bool)

    path = tmp_path / "report.txt"
    result = Summary.create(source=path, passed=True)
    assert result.outputs == {"source-file": path}
    assert result.metadata == {"passed": True}
    assert result.external_outputs == {"source-file"}
    _ResultLayout(Summary)._validate_outputs(
        "report", result.outputs, result.metadata, result.external_outputs
    )
    with pytest.raises(InvalidPackage, match="requires an absolute path"):
        _ResultLayout(Summary)._validate_outputs(
            "report", {"source-file": Path("report.txt")}, {}, frozenset()
        )
    with pytest.raises(InvalidPackage, match="Unknown fields"):
        Summary.create(source=path, typo=True)
    with pytest.raises(InvalidPackage, match="requires a Path"):
        Summary.create(source="report.txt", passed=True)
    with pytest.raises(InvalidPackage, match="requires bool"):
        Summary.create(source=path, passed=1)
    old = Summary(
        Record(Ref("summary/1.0"), interfaces={"test.summary": InterfaceData(version="1.0")})
    )
    with pytest.raises(InvalidPackage, match="missing metadata"):
        _ = old.passed
    with pytest.raises(InvalidPackage, match="does not provide source-file"):
        _ = old.source


class Chapter(BaseModel, strict=True):
    pages: int = Field(alias="page-count", gt=0)


class Statistics(BaseModel, strict=True):
    chapters: list[Chapter]
    counts: dict[str, int]


class Report(Interface):
    id = "test.statistics"
    version = "1.1"
    statistics = Metadata(Statistics)


class StatsOwner(PackageRecipe):
    result = Report


@pytest.mark.conan_remote
def test_model_metadata_round_trip(catalog: Catalog, tmp_path: Path) -> None:
    path = _recipe(
        tmp_path,
        "stats",
        """from tests.test_stage_context import StatsOwner

class Stats(StatsOwner):
    name = "book"
    version = "1.0"
""",
    )
    consumer = _recipe(
        tmp_path,
        "consumer",
        """from tests.test_stage_context import StatsOwner, Document

class Check(StatsOwner):
    name = "book-check"
    version = "1.0"
    result = Document
    requires = ("book/1.0",)
""",
    )
    execution = catalog.prepare(locked_recipe(catalog, path), expected=Context)
    data = {"chapters": [{"page-count": 8}], "counts": {"words": 2000}}
    stats = Statistics.model_validate(data)
    result = Report.create(statistics=stats)
    assert result.metadata == {"statistics": data}
    assert Report.create(statistics=data).metadata == result.metadata
    with pytest.raises(InvalidPackage, match=r"(?s)book/1\.0.*statistics.*chapters\.0\.page-count"):
        execution.publish(Result({}, {"statistics": {"chapters": [{"page-count": 0}]}}))
    execution.publish(result)
    reader = catalog.prepare(locked_recipe(catalog, consumer), expected=Context)
    report = reader.context.dependencies.one(Report)
    restored = assert_type(report.statistics, Statistics)
    assert restored == stats
    restored.chapters.clear()
    assert report.statistics.chapters[0].pages == 8


def test_model_metadata_validates_on_create_and_access() -> None:
    bad: JsonValue = {"chapters": [{"page-count": "bad"}], "counts": {}}
    with pytest.raises(InvalidPackage, match=r"(?s)Report.*statistics.*chapters\.0\.page-count"):
        Report.create(statistics=bad)
    record = Record(
        Ref("book/1.0"),
        interfaces={"test.statistics": InterfaceData(version="1.0", metadata={"statistics": bad})},
    )
    report = Report(record)
    assert report.ref == record.ref
    with pytest.raises(InvalidPackage, match=r"(?s)book/1.0.*statistics.*chapters\.0\.page-count"):
        _ = report.statistics


def test_model_metadata_requires_a_serializable_schema() -> None:
    with pytest.raises(InvalidPackage, match="Pydantic model subclass"):
        Metadata(BaseModel)

    class Details(BaseModel):
        value: object

    class Result(Interface):
        id = "test.result"
        version = "1.0"
        details = Metadata(Details)

    with pytest.raises(InvalidPackage, match="Result metadata 'details'"):
        Result.create(details=Details(value=object()))


@pytest.mark.conan_remote
def test_execution_requires_unchanged_lock(catalog: Catalog, tmp_path: Path) -> None:
    recipe = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    execution = catalog.prepare(recipe)
    recipe.lockfile.unlink()
    with pytest.raises(Conflict, match=r"conan\.lock"):
        _ = execution.context.options
    with pytest.raises(Conflict, match=r"conan\.lock"):
        execution.run(tmp_path / "output")
    assert not (tmp_path / "output").exists()


@pytest.mark.conan_remote
def test_prepared_run_uses_project_settings(catalog: Catalog, tmp_path: Path) -> None:
    declaration = (
        _PROJECT
        + """
    def context_options(self):
        return {"title": "Project title"}
"""
    )
    recipe = locked_recipe(catalog, _recipe(tmp_path, "project", declaration))
    assert catalog.prepare(recipe, expected=RenderContext).context.title == "Project title"
    execution = catalog.prepare(recipe, expected=RenderContext, title="Explicit title")
    published = execution.run_and_publish()
    assert Document(published).text.read_text() == "Explicit title"
    view = catalog.context(Ref("book/1.0"))
    assert view.ref == published.ref
    assert view.options == {"style": "bold"}
    assert not view.parameters
    hidden = ("catalog", "graph", "recipe", "lockfile", "run", "publish", "run_and_publish")
    for ctx in (view, execution.context):
        graph = Graph.from_context(ctx)
        assert graph is Graph.from_context(ctx)
        assert graph.root_ref == ctx.ref
        assert graph.options(ctx.ref) == ctx.options
        assert all(not hasattr(ctx, name) for name in hidden)
    with pytest.raises(InvalidPackage, match="no working recipe"):
        _ = view.recipe_dir
    with pytest.raises(InvalidPackage, match="development context"):
        catalog.prepare(recipe, dev=True).run_and_publish()
    with pytest.raises(InvalidPackage, match="boolean"):
        catalog.prepare(recipe, **{"dev": "false"})  # type: ignore[call-overload]


class ReportRecipe(PackageRecipe):
    result = Document
    label = "base"

    def context_options(self) -> dict[str, object]:
        return {"parameters": {"mode": "slow", "format": "plain"}}

    @classmethod
    def transform(cls, ctx: Context, directory: Path) -> Result:
        text = directory / "report.txt"
        text.write_text(f"{cls.label} {ctx.parameters['mode']} {ctx.parameters['format']}")
        return Document.create(text=text, pages=1)


@pytest.mark.conan_remote
def test_classmethod_and_tool_parameters_share_the_prepared_context(
    catalog: Catalog, tmp_path: Path
) -> None:
    path = _recipe(
        tmp_path,
        "tool",
        """from tests.test_stage_context import ReportRecipe

class Recipe(ReportRecipe):
    name = "report"
    version = "1.0"
    label = "project"
""",
    )
    recipe = locked_recipe(catalog, path)
    options = {"mode": "fast"}
    execution = catalog.prepare(recipe, parameters=options)
    options.clear()
    ctx = execution.context
    assert type(ctx) is Context
    assert ctx.parameters == {"mode": "fast", "format": "plain"}
    with pytest.raises(TypeError):
        ctx.parameters["format"] = "html"  # type: ignore[index]
    assert catalog.prepare(recipe).context.parameters["mode"] == "slow"
    assert not ctx.options
    record = execution.run_and_publish()
    assert Document(record).text.read_text() == "project fast plain"
    assert not catalog.context(record.ref).parameters


@pytest.mark.conan_remote
def test_callable_tool_and_function_share_graph_without_a_custom_context(
    catalog: Catalog, tmp_path: Path
) -> None:
    producer = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    catalog.prepare(producer).run_and_publish()
    path = _recipe(
        tmp_path,
        "analysis",
        """from tests.test_stage_context import Document
from vectra.api.recipes import PackageRecipe, Input

class Analyze:
    def __call__(self, ctx, directory):
        source = ctx.build_inputs.one(Document, declared_only=True)
        text = directory / "analysis.txt"
        text.write_text(source.text.read_text() + ctx.parameters["suffix"])
        return Document.create(text=text, pages=source.pages)

class Recipe(PackageRecipe):
    name = "analysis"
    version = "1.0"
    inputs = [Input("book/1.0", Document, "build")]
    result = Document
    transform = Analyze()
""",
    )
    recipe = locked_recipe(catalog, path)
    with trace_operations() as trace:
        execution = catalog.prepare(recipe, parameters={"suffix": "!"})
        ctx = execution.context
        assert ctx.build_inputs.one(Document).pages == 1
        assert not ctx.build_inputs.subgraph(ctx.build_inputs["book"])
        assert trace.package_downloads == 0
        result = execution.run()
        assert result.outputs["text"].read_text() == "Draft!"
        assert len([cmd for cmd in trace.commands if cmd[:2] == ("graph", "info")]) == 1


@pytest.mark.conan_remote
@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ("None", "context_options.*mapping"),
        ("{'parameters': 1}", "parameters.*mapping"),
        ("{'parameters': {1: 'bad'}}", "parameters.*string keys"),
        ("{'dev': True}", "cannot override.*dev"),
    ],
)
def test_invalid_context_settings_precede_graph_resolution(
    catalog: Catalog, tmp_path: Path, settings: str, message: str
) -> None:
    project = _PROJECT + f"    def context_options(self):\n        return {settings}\n"
    recipe = catalog.read_recipe(_recipe(tmp_path, "project", project))
    with trace_operations() as trace, pytest.raises(InvalidPackage, match=message):
        catalog.prepare(recipe)
    assert not trace.commands
