"""A primary and a downstream stage can share one transformation and result type."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

import pytest
from typing_extensions import assert_type

from tests.fixture_git import git_repository
from tests.helpers import locked_recipe
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.recipes import ComponentRecipe, StageRecipe
from vectra.api.records import Record, Ref
from vectra.api.runtime import (
    GitSources,
    Package,
    Stage,
    StageContext,
    StagePackage,
    StageResult,
    run_stage,
)
from vectra.api.workspace import Workspace


class Document(StagePackage):
    schema_version = "1.0"
    required_outputs = frozenset({"text"})
    required_metadata: ClassVar[Mapping[str, type]] = {"pages": int}


class Indexed(Document):
    required_outputs = frozenset({"index"})
    required_metadata: ClassVar[Mapping[str, type]] = {"format": str}


@dataclass(frozen=True)
class RenderContext(StageContext):
    title: str = "Draft"


def render(ctx: RenderContext, directory: Path) -> StageResult:
    output = directory / "document.txt"
    output.write_text(ctx.title)
    return StageResult({"text": output}, {"pages": 1})


def check_document(package: Record | Package) -> None:
    if not isinstance(package, Document) or not package.has_output("text"):
        raise InvalidPackage("Expected a text document")


SOURCE = Stage("source", Document, RenderContext, run=render)
COPY = Stage(
    "copy", Document, RenderContext, inputs=(Document,), run=render, check_input=check_document
)
CHECK = Stage("check", Document, StageContext, inputs=(Document,))


class Owner(ComponentRecipe):
    definition = SOURCE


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
    component_recipe = Owner
    definition = COPY
    upstream = {SOURCE: "1.0"}
    options = {"color": [True, False]}
    default_options = {"color": True}
"""
_CHECK = """from tests.test_stage_context import Owner, COPY, CHECK
from vectra.api.recipes import StageRecipe

class Check(StageRecipe):
    component = "book"
    component_recipe = Owner
    definition = CHECK
    upstream = {COPY: "1.0"}
"""


@pytest.mark.conan_remote
def test_same_stage_api_for_both_roles(catalog: Catalog, tmp_path: Path) -> None:
    project = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    ctx = catalog.context(project, expected=RenderContext, title="First edition")
    assert isinstance(project, StageRecipe) and project.definition is SOURCE
    assert ctx.recipe is project and ctx.is_primary
    assert ctx.ref == ctx.primary_ref == Ref("book/1.0")
    assert not ctx.upstream
    assert ctx.recipe_dir == tmp_path / "project"
    assert ctx.options == {"style": "bold"}
    result = assert_type(ctx.run(), StageResult)
    assert result.outputs["text"].read_text() == "First edition"
    primary = ctx.publish(result)
    assert Document(primary).metadata["pages"] == 1
    assert Document(primary).file("text").read_text() == "First edition"

    recipe = locked_recipe(catalog, _recipe(tmp_path, "copy", _COPY))
    copy = catalog.context(recipe, expected=RenderContext, title="Reprint")
    assert copy.recipe is recipe and not copy.is_primary
    assert copy.ref == Ref("book-copy/1.0") and copy.primary_ref == primary.ref
    assert copy.options == {"color": "True"}
    assert copy.upstream[SOURCE].file("text").read_text() == "First edition"
    release = copy.publish(copy.run())
    assert Document(release).file("text").read_text() == "Reprint"


@pytest.mark.conan_remote
def test_primary_publishes_only_validated_outputs(catalog: Catalog, tmp_path: Path) -> None:
    recipe = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
    ctx = catalog.context(recipe, expected=StageContext)
    with pytest.raises(InvalidPackage, match="missing outputs: text"):
        recipe.publish(catalog)
    with pytest.raises(InvalidPackage, match="missing outputs: text"):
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


def test_misplaced_definition_cannot_silently_publish_an_identity() -> None:
    with pytest.raises(InvalidPackage, match="Set definition"):

        class WrongDeclaration(ComponentRecipe):
            primary_stage = SOURCE


def test_inherited_result_fields(tmp_path: Path) -> None:
    assert Indexed.required_metadata == {"pages": int, "format": str}
    assert Indexed.required_outputs == {"text", "index"}
    assert Document.required_outputs == {"text"}
    with pytest.raises(InvalidPackage, match="Invalid metadata declaration"):

        class Broken(Document):
            required_metadata: ClassVar[Mapping[str, type]] = {"pages": str}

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
    project = locked_recipe(catalog, _recipe(tmp_path, "project", _PROJECT))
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
    component_results = {"book": {COPY: "latest"}}
""",
    )
    ctx = catalog.context(locked_recipe(catalog, consumer), expected=StageContext)
    assert ctx.components["book"].result(COPY).ref == first.ref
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
        + """    artifacts = {"text": "source.txt"}
    payload = {"pages": 2}
""",
    )
    (path.parent / "source.txt").write_text("prepared")
    copy = catalog.context(locked_recipe(catalog, path), expected=StageContext)
    release = Document(copy.publish())
    assert release.file("text").read_text() == "prepared"
    assert release.metadata["pages"] == 2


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
    definition = replace(COPY, result=NamedFiles)
""",
    )
    recipe = locked_recipe(catalog, path)
    copy = catalog.context(recipe, expected=RenderContext, title="Named files")
    named = NamedFiles(copy.publish(copy.run()))
    assert named.file("text").read_text() == "Named files"
    assert named.payload == {"pages": 1}

    path = _recipe(
        tmp_path,
        "invalid",
        _COPY
        + """    from dataclasses import replace
    def reject(package):
        from vectra.api.errors import InvalidPackage
        raise InvalidPackage(f"Rejected input {package.ref}")

    definition = replace(COPY, check_input=reject)
""",
    )
    invalid = locked_recipe(catalog, path)
    with pytest.raises(InvalidPackage, match=r"Rejected input book/1\.0"):
        catalog.context(invalid)
