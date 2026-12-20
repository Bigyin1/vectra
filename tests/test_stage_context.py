"""A primary and a downstream stage can share one transformation and result type."""

import json
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from pydantic import BaseModel, Field
from typing_extensions import assert_type

from tests.fixture_git import git_repository
from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.recipes import Component, StageRecipe
from vectra.api.records import JSON, Record, Ref
from vectra.api.runtime import (
    Artifact,
    GitSources,
    Metadata,
    Package,
    Stage,
    StageContext,
    StageResult,
)
from vectra.api.runtime.execution import run_stage
from vectra.api.workspace import Workspace


class Document(Package):
    schema_version = "1.0"
    text = Artifact()
    pages = Metadata(int)


class Indexed(Document):
    index = Artifact()
    format = Metadata(str)


@dataclass(frozen=True)
class RenderContext(StageContext):
    title: str = "Draft"


def render(ctx: RenderContext, directory: Path) -> StageResult:
    output = directory / "document.txt"
    output.write_text(ctx.title)
    return Document.create(text=output, pages=1)


class CopyContext(RenderContext):
    def validate_inputs(self) -> None:
        if not self.upstream[SOURCE].has_output("text"):
            raise InvalidPackage("Expected a text document")


SOURCE = Stage("source", Document, RenderContext, run=render)
COPY = Stage("copy", Document, CopyContext, run=render)
CHECK = Stage("check", Document, StageContext)


class Owner(StageRecipe):
    component_type = Component(primary=SOURCE)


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
_COPY = """from tests.test_stage_context import Owner, SOURCE, COPY
from vectra.api.recipes import StageRecipe

class Copy(StageRecipe):
    component = "book"
    component_type = Owner.component_type
    stage = COPY
    upstream = {SOURCE: "1.0"}
    options = {"color": [True, False]}
    default_options = {"color": True}
"""
_CHECK = """from tests.test_stage_context import Owner, COPY, CHECK
from vectra.api.recipes import StageRecipe

class Check(StageRecipe):
    component = "book"
    component_type = Owner.component_type
    stage = CHECK
    upstream = {COPY: "1.0"}
"""


@pytest.mark.conan_remote
def test_same_stage_api_for_both_roles(catalog: Catalog, tmp_path: Path) -> None:
    project = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    ctx = catalog.context(project, expected=RenderContext, title="First edition")
    assert isinstance(project, StageRecipe) and project.stage is SOURCE
    assert ctx.recipe is project and ctx.is_primary
    assert ctx.ref == ctx.primary_ref == Ref("book/1.0")
    assert not ctx.upstream
    assert ctx.recipe_dir == tmp_path / "project"
    assert ctx.options == {"style": "bold"}
    result = assert_type(ctx.run(), StageResult)
    assert result.outputs["text"].read_text() == "First edition"
    other = catalog.context(project, expected=RenderContext)
    with pytest.raises(InvalidPackage, match="context that ran"):
        other.publish(result)
    primary = ctx.publish(result)
    assert assert_type(Document(primary).pages, int) == 1
    assert assert_type(Document(primary).text, Path).read_text() == "First edition"

    recipe = locked_recipe(catalog, _recipe(tmp_path, "copy", _COPY))
    copy = catalog.context(recipe, expected=RenderContext, title="Reprint")
    assert copy.recipe is recipe and not copy.is_primary
    assert copy.ref == Ref("book-copy/1.0") and copy.primary_ref == primary.ref
    assert copy.options == {"color": "True"}
    assert copy.upstream[SOURCE].file("text").read_text() == "First edition"
    with pytest.raises(InvalidPackage, match="context that ran"):
        copy.publish(result)
    with pytest.raises(InvalidPackage, match="prepared result"):
        copy.publish()
    release = copy.publish(copy.run())
    assert Document(release).file("text").read_text() == "Reprint"


@pytest.mark.conan_remote
def test_primary_publishes_only_validated_outputs(catalog: Catalog, tmp_path: Path) -> None:
    recipe = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    ctx = catalog.context(recipe, expected=StageContext)
    with pytest.raises(InvalidPackage, match=r"StageContext\.publish"):
        recipe.publish(catalog)
    with pytest.raises(InvalidPackage, match="prepared result"):
        ctx.publish()
    result = ctx.run()
    with pytest.raises(InvalidPackage, match="missing metadata"):
        ctx.publish(StageResult(result.outputs))
    with pytest.raises(InvalidPackage, match="requires int"):
        ctx.publish(StageResult(result.outputs, {"pages": True}))
    record = assert_type(run_stage(catalog, recipe, publish=True), Record)
    assert Document(record).file("text").read_text() == "Draft"
    recipe.lockfile.write_text("{}")
    with pytest.raises(Conflict, match="changed during the stage"):
        ctx.publish(result)


@pytest.mark.conan_remote
@pytest.mark.parametrize("change", ["created", "removed", "updated"])
def test_components_lock_cannot_change_during_run(
    catalog: Catalog, tmp_path: Path, change: str
) -> None:
    recipe = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    assert isinstance(recipe, StageRecipe)
    path = recipe.stage_lockfile
    if change != "created":
        recipe.lock_components(catalog)
    ctx = catalog.context(recipe)
    result = ctx.run()
    if change == "removed":
        path.unlink()
    elif change == "created":
        recipe.lock_components(catalog)
    else:
        path.write_text(path.read_text() + "# refreshed\n")
    with pytest.raises(Conflict, match=r"components\.lock changed"):
        ctx.publish(result)


def test_missing_component_cannot_silently_publish_an_identity(
    catalog: Catalog, tmp_path: Path
) -> None:
    from vectra.api.errors import CatalogError

    path = _recipe(
        tmp_path,
        "empty",
        """from vectra.api.recipes import StageRecipe
class Recipe(StageRecipe):
    name = "empty"
    version = "1.0"
""",
    )
    with pytest.raises(CatalogError, match="needs a component_type"):
        catalog.read_recipe(path)


def test_inherited_result_fields(tmp_path: Path) -> None:
    with pytest.raises(InvalidPackage, match="missing metadata"):
        Indexed.create(text=tmp_path, index=tmp_path, pages=1)
    assert Indexed.required_outputs == {"text", "index"}
    assert Document.required_outputs == {"text"}
    with pytest.raises(InvalidPackage, match="inherited artifact"):

        class Renamed(Document):
            text = Artifact("renamed")

    with pytest.raises(InvalidPackage, match="Invalid metadata declaration"):

        class Broken(Document):
            pages = Metadata(str)  # type: ignore[assignment]  # Intentional incompatible override.

    with pytest.raises(InvalidPackage, match="missing outputs: text"):
        Indexed._validate_outputs("index", {"index": tmp_path})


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
    ctx = catalog.context(catalog.read_recipe(check), expected=StageContext)
    assert ctx.primary_ref == Ref("book/1.0")
    assert ctx.upstream[COPY].file("text").read_text() == "second"
    with pytest.raises(InvalidPackage, match="without recipe revisions"):
        ctx.publish(StageResult({"text": check}, {"pages": 1}))


def test_checkout_root_in_workspace(tmp_path: Path) -> None:
    class Scripts(Package):
        schema_version = "1.0"
        sources = GitSources()

    root = git_repository(tmp_path / "repo", {"stage/run.tcl": "", "shared/setup.tcl": ""})
    editable = Record(Ref("tools/1.0"), primary=True, has_source=True, schema_version="1.0")
    record = editable._with_contents(source=root / "stage", is_editable=True)
    assert Scripts(record).sources == root


@pytest.mark.conan_remote
def test_primary_keeps_selected_component_results(catalog: Catalog, tmp_path: Path) -> None:
    project = locked_recipe(
        catalog,
        _recipe(
            tmp_path,
            "project",
            _PROJECT + "    from vectra.api.recipes import Component\n"
            "    from tests.test_stage_context import COPY, SOURCE\n"
            "    component_type = Component(primary=SOURCE, final=COPY)\n",
        ),
    )
    run_stage(catalog, project, publish=True)
    copy = locked_recipe(catalog, _recipe(tmp_path, "copy", _COPY))
    first = run_stage(catalog, copy, publish=True)
    consumer = _recipe(
        tmp_path,
        "consumer",
        """from tests.test_stage_context import Owner, COPY

class Consumer(Owner):
    name = "library"
    version = "1.0"
    requires_packages = ("book/1.0",)
""",
    )
    ctx = catalog.context(locked_recipe(catalog, consumer), expected=StageContext)
    book = ctx.components["book"]
    assert book.final_stage is COPY
    assert book.selected_stages == {"source", "copy"}
    assert not ctx._selected_stages
    assert book.result() is book.result(COPY)
    assert book.result().ref == first.ref
    assert book.result(SOURCE).ref == book.ref
    assert not ctx.private
    release = ctx.publish(ctx.run())
    newer = _recipe(tmp_path, "new", _COPY + '    version = "2.0"\n')
    second = run_stage(catalog, locked_recipe(catalog, newer), publish=True)
    assert second.ref != first.ref
    assert catalog.context(release.ref).components["book"].result(COPY).ref == first.ref


@pytest.mark.conan_remote
def test_declared_stage_outputs_need_no_transformation(catalog: Catalog, tmp_path: Path) -> None:
    project = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    run_stage(catalog, project, publish=True)
    path = _recipe(
        tmp_path,
        "copy",
        _COPY
        + """    from dataclasses import replace
    stage = replace(COPY, run=None)
    artifacts = {"text": "source.txt"}
    payload = {"pages": 2}
""",
    )
    (path.parent / "source.txt").write_text("prepared")
    copy = catalog.context(locked_recipe(catalog, path), expected=StageContext)
    release = Document(copy.publish())
    assert release.file("text").read_text() == "prepared"
    assert release.pages == 2


class NamedFiles(Package):
    schema_version = "1.0"
    required_outputs = frozenset({"text"})


@pytest.mark.conan_remote
def test_downstream_named_files_and_primary_check(catalog: Catalog, tmp_path: Path) -> None:
    project = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    run_stage(catalog, project, publish=True)
    path = _recipe(
        tmp_path,
        "copy",
        _COPY
        + """    from dataclasses import replace
    from tests.test_stage_context import NamedFiles
    stage = replace(COPY, result=NamedFiles)
""",
    )
    recipe = locked_recipe(catalog, path)
    copy = catalog.context(recipe, expected=RenderContext, title="Named files")
    with pytest.raises(InvalidPackage, match="Expected NamedFiles"):
        copy.run()
    named = NamedFiles(copy.publish(StageResult({"text": path}, {"pages": 1})))
    assert named.file("text").read_text() == path.read_text()
    assert named.payload == {"pages": 1}

    path = _recipe(
        tmp_path,
        "invalid",
        _COPY
        + """    from dataclasses import replace
    from tests.test_stage_context import RenderContext
    class Reject(RenderContext):
        def validate_inputs(self):
            from vectra.api.errors import InvalidPackage
            raise InvalidPackage(f"Rejected input {self.upstream['source'].ref}")
    stage = replace(COPY, context=Reject)
""",
    )
    invalid = locked_recipe(catalog, path)
    with pytest.raises(InvalidPackage, match=r"Rejected input book/1\.0"):
        catalog.context(invalid)


def test_declarative_result_contract(tmp_path: Path) -> None:
    class Summary(Package):
        schema_version = "1.1"
        source = Artifact("source-file", external=True)
        passed = Metadata(bool)

    path = tmp_path / "report.txt"
    result = Summary.create(source=path, passed=True)
    assert result.outputs == {"source-file": path}
    assert result.metadata == {"passed": True}
    assert Summary.external_outputs == {"source-file"}
    with pytest.raises(InvalidPackage, match="Unknown fields"):
        Summary.create(source=path, typo=True)
    with pytest.raises(InvalidPackage, match="requires a Path"):
        Summary.create(source="report.txt", passed=True)
    with pytest.raises(InvalidPackage, match="requires bool"):
        Summary.create(source=path, passed=1)
    old = Summary(Record(Ref("summary/1.0"), primary=True, schema_version="1.0"))
    with pytest.raises(InvalidPackage, match="missing metadata"):
        _ = old.passed
    with pytest.raises(InvalidPackage, match="does not provide source-file"):
        _ = old.source


class Chapter(BaseModel, strict=True):
    pages: int = Field(alias="page-count", gt=0)


class Statistics(BaseModel, strict=True):
    chapters: list[Chapter]
    counts: dict[str, int]


class Report(Package):
    schema_version = "1.1"
    statistics = Metadata(Statistics)


STATS = Stage("stats", Report, StageContext)


class StatsOwner(StageRecipe):
    component_type = Component(primary=STATS)


@pytest.mark.conan_remote
def test_model_metadata_round_trip(catalog: Catalog, tmp_path: Path) -> None:
    primary = _recipe(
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
        """from tests.test_stage_context import StatsOwner, STATS, CHECK

class Check(StatsOwner):
    component = "book"
    stage = CHECK
    upstream = {STATS: "1.0"}
""",
    )
    ctx = catalog.context(locked_recipe(catalog, primary), expected=StageContext)
    data = {"chapters": [{"page-count": 8}], "counts": {"words": 2000}}
    stats = Statistics.model_validate(data)
    result = Report.create(statistics=stats)
    assert result.metadata == {"statistics": data}
    assert Report.create(statistics=data).metadata == result.metadata
    with pytest.raises(InvalidPackage, match=r"(?s)stats.*statistics.*chapters\.0\.page-count"):
        ctx.publish(StageResult({}, {"statistics": {"chapters": [{"page-count": 0}]}}))
    ctx.publish(result)
    reader = catalog.context(locked_recipe(catalog, consumer), expected=StageContext)
    report = reader.upstream[STATS]
    restored = assert_type(report.statistics, Statistics)
    assert restored == stats
    restored.chapters.clear()
    assert report.statistics.chapters[0].pages == 8


def test_model_metadata_validates_on_create_and_access() -> None:
    bad: JSON = {"chapters": [{"page-count": "bad"}], "counts": {}}
    with pytest.raises(InvalidPackage, match=r"(?s)Report.*statistics.*chapters\.0\.page-count"):
        Report.create(statistics=bad)
    record = Record(Ref("book/1.0"), {"statistics": bad}, primary=True, schema_version="1.0")
    report = Report(record)
    assert report.ref == record.ref
    with pytest.raises(InvalidPackage, match=r"(?s)book/1.0.*statistics.*chapters\.0\.page-count"):
        _ = report.statistics


def test_model_metadata_requires_a_serializable_schema() -> None:
    with pytest.raises(InvalidPackage, match="Pydantic model subclass"):
        Metadata(BaseModel)

    class Details(BaseModel):
        value: object

    class Result(Package):
        schema_version = "1.0"
        details = Metadata(Details)

    with pytest.raises(InvalidPackage, match="Result metadata 'details'"):
        Result.create(details=Details(value=object()))


def test_workspace_uses_latest_local_stage_results(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    workspace = Workspace(catalog, tmp_path / "conanws.yml")
    monkeypatch.chdir(tmp_path)
    workspace.add(owner.lockfile.parent)
    duplicate = locked_recipe(catalog, _recipe(tmp_path, "copy", _COPY))
    workspace.add(duplicate.lockfile.parent)
    reader = locked_recipe(catalog, _recipe(tmp_path, "check", _CHECK))
    with pytest.raises(InvalidPackage, match="Run stage 'source'"):
        catalog.context(duplicate)
    initial = catalog.context(owner, expected=RenderContext, title="Original").run()
    ctx = catalog.context(duplicate, expected=RenderContext, title="Copy")
    assert ctx.upstream[SOURCE].text == initial.outputs["text"]
    assert ctx.upstream[SOURCE].pages == 1
    with pytest.raises(InvalidPackage, match="Run stage 'copy'"):
        catalog.context(reader)
    first = ctx.run()
    old = catalog.context(reader, expected=StageContext).upstream[COPY]
    assert old.text.read_text() == "Copy"
    assert old.text == first.outputs["text"]
    assert old.pages == 1
    latest = catalog.context(duplicate, expected=RenderContext, title="Updated").run()
    current = catalog.context(reader, expected=StageContext).upstream[COPY]
    assert current.text == latest.outputs["text"]
    assert current.text.read_text() == "Updated"
    assert old.text.read_text() == "Copy"
    assert current.primary_ref == Ref("book/1.0")
    current.text.unlink()
    with pytest.raises(InvalidPackage, match=r"not a regular file.*Run stage 'copy'"):
        catalog.context(reader)


def test_workspace_rejects_unusable_results(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    ctx = catalog.context(owner, expected=RenderContext)
    result = ctx.run()
    path = ctx.recipe_dir / ".build" / ctx.graph.package_id(ctx.ref) / "result.json"
    saved = json.loads(path.read_text())
    metadata = saved["vectra"]
    assert metadata["payload"]["outputs"] == {"text": "document.txt"}
    assert saved["files"] == {"document.txt": str(result.outputs["text"].relative_to(path.parent))}
    monkeypatch.chdir(tmp_path)
    Workspace(catalog).add(ctx.recipe_dir)
    reader = locked_recipe(catalog, _recipe(tmp_path, "copy", _COPY))
    for changes, reason in (
        ({"ref": "book/2.0"}, "belongs to book/2.0"),
        ({"vectra": {**metadata, "schema_version": "3.0"}}, "schema changed"),
        ({"vectra": {**metadata, "primary": False}}, "declaration changed"),
        ({"package_id": "wrong"}, "package ID changed"),
        ({"inputs": {"wrong": "other/1.0"}}, "Inputs changed"),
        ({"files": {}}, "files differ"),
        ({"files": {"document.txt": str(tmp_path / "other.txt")}}, "relative path"),
        ({"vectra": {**metadata, "payload": {"pages": False}}}, "requires int"),
    ):
        path.write_text(json.dumps({**saved, **changes}))
        with pytest.raises(InvalidPackage, match=reason):
            catalog.context(reader)
    path.write_text("{")
    with pytest.raises(InvalidPackage, match=r"(?s)result.json.*Run stage 'source'"):
        catalog.context(reader)


def test_failed_and_temporary_runs_keep_last_successful_result(
    catalog: Catalog, tmp_path: Path
) -> None:
    recipe = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    ctx = catalog.context(recipe, expected=RenderContext, title="Local")
    ctx.run()
    path = ctx.recipe_dir / ".build" / ctx.graph.package_id(ctx.ref) / "result.json"
    original = path.read_bytes()
    other = catalog.context(recipe, expected=RenderContext, title="Temporary")
    other.run(tmp_path / "scratch")
    run_stage(catalog, recipe, publish=True)
    assert path.read_bytes() == original
    bad = Stage("source", Document, RenderContext, run=lambda _ctx, _dir: StageResult({}))
    with pytest.raises(InvalidPackage, match="missing outputs"):
        replace(ctx, stage=bad).run()
    assert path.read_bytes() == original


def test_workspace_uses_conan_configuration_and_checks_direct_inputs(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    monkeypatch.chdir(tmp_path)
    workspace = Workspace(catalog)
    workspace.add(owner.lockfile.parent)
    duplicate = locked_recipe(catalog, _recipe(tmp_path, "copy", _COPY))
    workspace.add(duplicate.lockfile.parent)
    reader = locked_recipe(catalog, _recipe(tmp_path, "check", _CHECK))

    bold = catalog.context(owner, expected=RenderContext, title="Bold").run()
    with trace_operations() as trace:
        copy = catalog.context(duplicate, expected=RenderContext)
        copied = copy.run()
    assert [cmd[:2] for cmd in trace.commands] == [("graph", "info")]
    assert copy.upstream[SOURCE].text == bold.outputs["text"]

    profile = catalog._client.home / "profiles/default"
    default = profile.read_text()
    profile.write_text(default + "\n[options]\nbook/*:style=plain\n")
    with pytest.raises(InvalidPackage, match="Run stage 'source'"):
        catalog.context(duplicate)
    plain = catalog.context(owner, expected=RenderContext, title="Plain").run()
    assert (
        catalog.context(duplicate, expected=RenderContext).upstream[SOURCE].text
        == plain.outputs["text"]
    )
    # Copy's own package ID excludes its requirements. Its inputs still have to match.
    with pytest.raises(InvalidPackage, match=r"Inputs changed.*Run stage 'copy'"):
        catalog.context(reader)

    profile.write_text(default)
    assert (
        catalog.context(duplicate, expected=RenderContext).upstream[SOURCE].text
        == bold.outputs["text"]
    )
    assert (
        catalog.context(reader, expected=StageContext).upstream[COPY].text == copied.outputs["text"]
    )


def test_workspace_uses_recipe_layout_for_dynamic_outputs(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _recipe(
        tmp_path,
        "project",
        """from vectra.api.recipes import Component, StageRecipe
from vectra.api.runtime import Package, Stage, StageContext, StageResult

class Bundle(Package):
    schema_version = "1.0"

def generate(ctx, directory):
    file = directory / "generated.sv"
    file.write_text("module generated; endmodule")
    return StageResult({"rtl/generated.sv": file}, {"units": [{"name": "generated"}]})

class Project(StageRecipe):
    component_type = Component(primary=Stage("generate", Bundle, StageContext, run=generate))
    name = "bundle"
    version = "1.0"

    def layout(self):
        super().layout()
        self.folders.build = "custom/" + self.folders.build
""",
    )
    ctx = catalog.context(locked_recipe(catalog, path), expected=StageContext)
    result = ctx.run()
    assert result.outputs["rtl/generated.sv"].is_relative_to(ctx.recipe_dir / "custom/.build")
    moved = tmp_path / "moved"
    ctx.recipe_dir.rename(moved)
    monkeypatch.chdir(tmp_path)
    Workspace(catalog).add(moved)
    local = catalog.resolve(ctx.ref).artifact()
    assert local.payload == {"units": ({"name": "generated"},)}
    assert local.files["rtl/generated.sv"].is_relative_to(moved)
    assert local.files["rtl/generated.sv"].read_text() == "module generated; endmodule"
