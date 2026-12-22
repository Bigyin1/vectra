"""Resolve RTL models embedded in a component package or available on shared storage."""

from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]
from vectra_rtl import RtlSources, rtl, source_list
from vectra_rtl._internal.slang.pipeline import check_sources
from vectra_rtl.context import RtlContext

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_git import git_commit, git_repository, git_upstream, write_files
from tests.fixture_publication import publish
from tests.graph_helpers import Graph
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.packages.metadata import InterfaceData
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import Ref
from vectra.api.runtime import Context, Interface, Package, Result
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer

_TECH = Ref("demo.techlib/1.0")


class TechnologyData(Interface):
    id = "test.technology"
    version = "2.1"


class Technology(Package):
    requires_interfaces = (
        TechnologyData,
        RtlSources,
    )


def _library_recipe(directory: Path, fields: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "conanfile.py"
    path.write_text(
        """from tests.test_packaged_models import Technology
from vectra_rtl.recipes import RtlModelsRecipe

class Recipe(RtlModelsRecipe):
    name = "demo.techlib"
    version = "1.0"
    result = Technology
"""
        + fields
    )
    return path


def _publish_techlib(catalog: Catalog, directory: Path, shared: Path) -> Ref:
    path = _library_recipe(
        directory,
        "    track_sources = False\n"
        "    artifacts = {\n"
        "        'rtl/support.sv': 'rtl/support.sv',\n"
        "    }\n",
    )
    rtl = directory / "rtl"
    rtl.mkdir()
    (rtl / "sources.yaml").write_text(f"""filesets:
  rtl:
    add: [support.sv, '{shared / "stdcells.sv"}']
    incdirs: ['{shared / "include"}']
targets: {{default: {{filesets: [rtl]}}}}
""")
    (rtl / "support.sv").write_text("module support; endmodule\n")

    recipe = locked_recipe(catalog, path)
    external = {"rtl/stdcells.sv": shared / "stdcells.sv", "stdcells.gds": shared / "stdcells.gds"}
    result = Result({**recipe.declared_files(), **external}, external_outputs=frozenset(external))
    return catalog.prepare(recipe).publish(result).ref


@pytest.mark.conan_remote
def test_external_library_models_participate_in_the_source_list(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path
) -> None:
    shared = tmp_path / "shared"
    (shared / "include").mkdir(parents=True)
    (shared / "stdcells.sv").write_text("module stdcells; support cells(); endmodule\n")
    (shared / "stdcells.gds").write_bytes(b"shared layout")
    techlib = _publish_techlib(catalog, tmp_path / "techlib", shared)

    exported = catalog._client.cache_path(str(techlib)) / "conandata.yml"
    assert "files" not in yaml.safe_load(exported.read_text())["vectra"]
    assert set(catalog.resolve(techlib)._recipe(techlib).bundled_files) == {
        "rtl/sources.yaml",
        "rtl/support.sv",
    }

    reader = Catalog(conan_server.configure(tmp_path / "consumer-cache"))
    root = tmp_path / "consumer"
    path = write_rtl_recipe(root, Ref("demo.test/1.0"), '    requires = ("demo.techlib/1.0",)\n')
    (root / "top.sv").write_text("module top; stdcells cells(); endmodule\n")
    (root / "sources.yaml").write_text(
        "filesets: {rtl: {add: [top.sv]}}\ntargets: {default: {filesets: [rtl]}}\n"
    )
    project = locked_recipe(reader, path)
    package = reader.get(techlib)
    assert Technology(package).interface(TechnologyData).published_version == "2.1"
    assert RtlSources(package).metadata is None
    assert package.source is None
    assert package.files["rtl/stdcells.sv"] == shared / "stdcells.sv"
    assert package.files["stdcells.gds"] == shared / "stdcells.gds"

    sources = source_list(reader, project, "top", target="synth")
    assert sources.files == (
        package.files["rtl/support.sv"],
        shared / "stdcells.sv",
        root / "top.sv",
    )
    assert (
        sources.files_for(
            *(ref for ref in sources.dependencies if ref.package_name != _TECH.package_name)
        )
        == ()
    )
    assert sources.incdirs == (shared / "include",)
    assert sources.omitted_dependencies == ()

    (shared / "stdcells.sv").unlink()
    with pytest.raises(InvalidPackage, match=r"Missing source path.*shared/stdcells\.sv"):
        source_list(reader, project, "top", target="synth")


@pytest.mark.conan_remote
@pytest.mark.parametrize("editable", [False, True], ids=["published", "partial-workspace"])
def test_rtl_batches_git_sources_and_packaged_models(
    conan_server: LocalServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, editable: bool
) -> None:
    env = Sandbox(conan_server, tmp_path / "inputs")
    fileset = "filesets: {rtl: {add: [%s]}}\ntargets: {default: {filesets: [rtl]}}\n"
    soft = env.publish(
        env.package(
            Ref("demo.shared/1.0"),
            sources={
                "sources.yaml": fileset % "shared.sv",
                "shared.sv": "module shared; endmodule\n",
            },
        )
    )
    library = env.package(_TECH, files={"rtl/cells.sv": "module cells; endmodule\n"})

    library.interfaces = {
        "vectra.rtl": InterfaceData(version="1.0", metadata={"rtl_kind": "models"})
    }
    env.publish(library)

    requirements: tuple[str, ...] = (str(soft.ref.without_revision()), str(_TECH))
    root = tmp_path / "project"
    if editable:
        local = Ref("demo.local/1.0")
        write_rtl_recipe(tmp_path / "local", local)
        write_files(
            tmp_path / "local",
            {"sources.yaml": fileset % "local.sv", "local.sv": "module local_design; endmodule\n"},
        )
        Workspace(env.catalog, root / "conanws.yml").add(tmp_path / "local")
        requirements += (str(local),)

    recipe = write_rtl_recipe(root, Ref("demo.top/1.0"), f"    requires = {requirements!r}\n")
    write_files(root, {"sources.yaml": fileset % "top.sv", "top.sv": "module top; endmodule\n"})
    monkeypatch.chdir(root)
    project = locked_recipe(env.catalog, recipe)
    _check_rtl_fetches(env.new_catalog(), project, editable=editable)


def _check_rtl_fetches(reader: Catalog, project: PackageRecipe, *, editable: bool) -> None:
    with trace_operations() as cold:
        sources = source_list(reader, project)
    with trace_operations() as warm:
        assert source_list(reader, project) == sources

    expected = {"top.sv", "shared.sv", "cells.sv"}
    if editable:
        expected.add("local.sv")
    assert {path.name for path in sources.files} == expected
    assert {
        path.name
        for path in sources.files_for(
            *(ref for ref in sources.dependencies if ref.package_name != _TECH.package_name)
        )
    } == expected - {"top.sv", "cells.sv"}
    assert cold.source_clones == 1
    assert warm.source_clones == warm.recipe_downloads == warm.package_downloads == 0
    for trace in (cold, warm):
        assert [command[0] for command in trace.commands] == ["graph", "install"]


@pytest.mark.conan_remote
def test_technology_library_models_can_come_from_git(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = tmp_path / "checkout"
    directory = checkout / "technology"
    path = _library_recipe(
        directory,
        "    track_sources = True\n    artifacts = {'timing.lib': 'timing.lib'}\n",
    )
    model = "module cells; endmodule\n"
    write_files(
        directory,
        {
            "sources.yaml": (
                "filesets: {rtl: {add: [rtl/cells.sv]}}\ntargets: {default: {filesets: [rtl]}}\n"
            ),
            "rtl/cells.sv": model,
            "timing.lib": "timing",
        },
    )
    gds = write_files(tmp_path / "nfs", {"layout.gds": "layout"})["layout.gds"]
    locked_recipe(catalog, path)
    git_upstream(git_repository(checkout), tmp_path / "origin.git")
    published = catalog.prepare(catalog.read_recipe(path)).publish(
        Result(
            {"timing.lib": directory / "timing.lib", "layout.gds": gds},
            external_outputs=frozenset({"layout.gds"}),
        )
    )
    git_commit(checkout, {"technology/rtl/cells.sv": "module edited; endmodule\n"}, push=True)

    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    record = reader.get(published.ref)
    assert record.has_source and record.source is None
    assert record.files["timing.lib"].read_text() == "timing"
    assert record.files["layout.gds"] == gds
    assert "rtl/cells.sv" not in record.file_names

    (source,) = source_list(reader, record.ref, target="synth").files
    assert source.is_relative_to(reader._client.home)
    assert source.read_text() == model

    workspace = Workspace(reader, tmp_path / "workspace/conanws.yml")
    workspace.add(directory)
    monkeypatch.chdir(workspace.path.parent)
    assert source_list(reader, _TECH, target="synth").files == (directory / "rtl/cells.sv",)


@pytest.mark.conan_remote
@pytest.mark.parametrize(
    ("coordinates", "fields"),
    [
        pytest.param(
            "demo.soc/1.0",
            "    fixed_top = True\n",
            id="rtl",
        ),
        pytest.param(
            "demo.sram/1.0",
            "    track_sources = False\n    fixed_top = True\n",
            id="memory",
        ),
    ],
)
def test_design_pins_its_technology_library_from_its_lockfile(
    catalog: Catalog, tmp_path: Path, coordinates: str, fields: str
) -> None:
    original = _publish_techlib(catalog, tmp_path / "old-library", tmp_path / "shared-old")
    path = write_rtl_recipe(
        tmp_path / "project",
        Ref(coordinates),
        fields + "    requires = ('demo.techlib/1.0',)\n",
    )
    source_dir = path.parent / "rtl" if "track_sources" in fields else path.parent
    source_dir.mkdir(exist_ok=True)
    (source_dir / "sources.yaml").write_text("targets: {synth: {tops: [design]}}\n")
    recipe = locked_recipe(catalog, path)
    if recipe.track_sources:
        git_upstream(git_repository(path.parent), tmp_path / "origin.git")
    library = PackageInput(
        Ref("demo.techlib/2.0"),
        interfaces={"vectra.rtl": InterfaceData(version="1.0", metadata={"rtl_kind": "models"})},
    )
    newer = publish(catalog, FIXTURE_RECIPE, library).ref
    assert original != newer

    design = catalog.prepare(recipe).publish()

    assert catalog.context(design.ref).dependencies.one(Technology).ref == original
    with pytest.raises(Conflict):
        Graph(
            catalog,
            PackageInput(Ref("demo.consumer/1.0")),
            dependencies=(design.ref, newer),
        )


@pytest.mark.conan_remote
def test_named_dependency_downloads_only_the_requested_package(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "selective-dependencies", namespace="demo")
    data = env.publish(env.package(Ref("demo.data/1.0"), files={"data.txt": "dependency"}))
    library = env.package(_TECH, files={"technology.lef": "library"})

    library.interfaces = {
        "vectra.rtl": InterfaceData(version="1.0", metadata={"rtl_kind": "models"})
    }
    technology = env.publish(library, dependencies=(data.ref,))
    design = env.package(Ref("demo.soc/1.0"), sources={"soc.sv": "module soc; endmodule\n"})

    design.interfaces = {
        "vectra.rtl": InterfaceData(version="1.0", metadata={"rtl_kind": "hard-macro"})
    }
    soc = env.publish(design, dependencies=(technology.ref,))
    reader = env.new_catalog()

    with trace_operations() as trace:
        selected = reader.context(soc.ref).dependencies[_TECH.package_name]
        assert selected.ref == technology.ref
        assert trace.package_downloads == 0
        assert selected.files["technology.lef"].read_text() == "library"
    assert trace.downloaded_packages == (_TECH.package_name,)
    assert trace.source_clones == 0


@pytest.mark.conan_remote
def test_external_memory_model_with_a_manifest(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path
) -> None:
    compiled = tmp_path / "compiler-output"
    compiled.mkdir()
    model = compiled / "model.sv"
    model.write_text("module memory; endmodule\n")
    (compiled / "unpublished.sv").write_text("module memory; endmodule\n")
    (compiled / "timing.vh").write_text("`define LATENCY 1\n")
    path = write_rtl_recipe(
        tmp_path / "memory",
        Ref("demo.memory/1.0"),
        "    track_sources = False\n"
        "    fixed_top = True\n"
        "    artifacts = {'report.txt': 'report.txt'}\n",
    )
    (path.parent / "report.txt").write_text("Optional publication output")
    manifest = path.parent / "rtl/sources.yaml"
    manifest.parent.mkdir()
    manifest.write_text(f"""filesets:
  rtl: {{add: ['{model}'], incdirs: ['{compiled}']}}
targets:
  synth:
    filesets: [rtl]
    defines: [MEMORY_SYNTH]
    tops: [memory]
""")
    execution = catalog.prepare(locked_recipe(catalog, path), expected=Context)
    files = {"rtl/memory.sv": model}
    other_manifest = tmp_path / "other.yaml"
    other_manifest.write_text("targets: {synth: {tops: [other]}}\n")
    with pytest.raises(
        InvalidPackage, match=r"Publication must use the declared rtl/sources\.yaml"
    ):
        execution.publish(
            Result(
                {**files, "rtl/sources.yaml": other_manifest},
                external_outputs=frozenset(files),
            )
        )
    with pytest.raises(InvalidPackage, match=r"rtl/sources\.yaml must be included"):
        execution.publish(
            Result(
                {**files, "rtl/sources.yaml": manifest},
                external_outputs=frozenset({*files, "rtl/sources.yaml"}),
            )
        )

    published = execution.publish(Result(files, external_outputs=frozenset(files)))
    assert files == {"rtl/memory.sv": model}
    assert set(published.file_names) == {"rtl/memory.sv", "rtl/sources.yaml"}
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    sources = RtlSources(reader.info(published.ref)).sources(reader, target="synth")
    assert sources.files == (model,)
    assert (
        sources.files_for(
            *(ref for ref in sources.dependencies if ref.package_name != _TECH.package_name)
        )
        == ()
    )
    assert sources.tops == ("memory",)
    assert sources.defines == ("MEMORY_SYNTH",)
    assert sources.incdirs == (compiled,)

    model.write_text("module other; endmodule\n")
    sources = RtlSources(reader.info(published.ref)).sources(reader, target="synth")
    assert sources.tops == ("memory",)
    assert check_sources(sources).issues[0].code == "MissingTop"


class LocalModels(RtlSources):
    id = "vectra.rtl"

    @staticmethod
    def source_variables_hook(root: Path) -> dict[str, str]:
        import os

        assert root.name == "rtl"
        return {"VECTRA_TEST_EDA_HOME": os.environ["VECTRA_TEST_DC_HOME"]}


@pytest.mark.conan_remote
def test_thin_verilog_library_prepares_its_own_path_variables(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = Ref("demo.designware/1.0")
    path = write_rtl_recipe(
        tmp_path / "designware",
        ref,
        """    track_sources = False

    def source_variables_hook(self, root):
        from subprocess import check_output
        from sys import executable

        command = "import os; print(os.environ['VECTRA_TEST_DC_HOME'])"
        home = check_output([executable, "-c", command], text=True).strip()
        return {"VECTRA_TEST_EDA_HOME": home}
""",
    )
    monkeypatch.delenv("VECTRA_TEST_DC_HOME", raising=False)
    write_files(
        path.parent,
        {
            "rtl/sources.yaml": (
                "filesets:\n  rtl:\n    vlibs: ['${VECTRA_TEST_EDA_HOME}/models']\n"
                "targets: {default: {filesets: [rtl]}}\n"
            )
        },
    )
    published = catalog.prepare(locked_recipe(catalog, path)).publish()
    assert published.file_names == ("rtl/sources.yaml",)
    assert not published.has_source

    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    root = tmp_path / "consumer"
    path = write_rtl_recipe(
        root,
        Ref("demo.soc/1.0"),
        """    @classmethod
    def resolve_inputs(cls):
        from tests.test_packaged_models import LocalModels
        from vectra.api.recipes import Input
        yield Input("demo.designware/1.0", LocalModels, "runtime")
""",
    )
    write_files(
        root,
        {
            "sources.yaml": (
                "filesets:\n  rtl:\n    add: [top.sv]\n"
                "    vlibs: ['${VECTRA_TEST_EDA_HOME}/models']\n"
                "targets: {default: {filesets: [rtl]}}\n"
            ),
            "top.sv": "module top; leaf dut(); endmodule\n",
            "models/local.v": "module local_model; endmodule\n",
        },
    )
    monkeypatch.setenv("VECTRA_TEST_EDA_HOME", str(root))
    recipe = locked_recipe(reader, path)
    for worker in ("worker-a", "worker-b"):
        installation = tmp_path / worker
        write_files(installation, {"models/leaf.v": "module leaf; endmodule\n"})
        monkeypatch.setenv("VECTRA_TEST_DC_HOME", str(installation))
        sources = source_list(reader, recipe, "top", target="synth")
        assert sources.files == (root / "top.sv",)
        assert sources.vlibs == (installation / "models", root / "models")
        assert sources.package_files == ()

    ctx = reader.prepare(recipe, expected=RtlContext).context
    assert ctx.sources("top", target="synth").vlibs == sources.vlibs
    with trace_operations() as repeat:
        assert rtl.sources(ctx, root=ctx.dependencies.one(LocalModels), target="synth").vlibs == (
            installation / "models",
        )
        assert ctx.sources("top", target="synth").vlibs == sources.vlibs
    assert not repeat.commands

    path = write_rtl_recipe(root, Ref("demo.soc/1.0"), '    requires = ("demo.designware/1.0",)\n')
    assert source_list(reader, locked_recipe(reader, path), "top", target="synth").vlibs == (
        root / "models",
    )
    workspace = Workspace(reader, tmp_path / "workspace/conanws.yml")
    workspace.add(tmp_path / "designware")
    monkeypatch.chdir(workspace.path.parent)
    recipe = locked_recipe(reader, path)
    assert source_list(reader, recipe, "top", target="synth").vlibs == sources.vlibs


class CustomModels(RtlSources):
    id = "vectra.rtl"
    version = "2.1"


class ConsumerModels(Interface):
    id = "vectra.rtl"
    version = "3.0"

    @classmethod
    def accepts_version(cls, version: str) -> bool:
        return version == "2.1"

    @staticmethod
    def source_variables_hook(root: Path) -> dict[str, str]:
        return {"MODEL_DIR": str(root)}


class LibraryModels(Package):
    requires_interfaces = (ConsumerModels,)


@pytest.mark.conan_remote
@pytest.mark.parametrize("reader", [ConsumerModels, LibraryModels])
def test_rtl_uses_consumer_contract_by_id(
    catalog: Catalog, tmp_path: Path, reader: type[Package]
) -> None:
    model = write_rtl_recipe(
        tmp_path / "model",
        Ref("models/1.0"),
        """    from tests.test_packaged_models import CustomModels as result
    track_sources = False
    artifacts = {"rtl/cell.sv": "cell.sv"}
""",
    )
    write_files(
        model.parent,
        {
            "cell.sv": "module cell_model; endmodule",
            "rtl/sources.yaml": (
                "filesets: {rtl: {add: ['${MODEL_DIR}/cell.sv']}}\n"
                "targets: {default: {filesets: [rtl]}}\n"
            ),
        },
    )
    published = catalog.prepare(locked_recipe(catalog, model)).publish()
    with pytest.raises(InvalidPackage, match=r"RtlSources expects 1\.0"):
        source_list(catalog, published.ref)

    project = write_rtl_recipe(
        tmp_path / "consumer",
        Ref("consumer/1.0"),
        f"""    @classmethod
    def resolve_inputs(cls):
        from tests.test_packaged_models import {reader.__name__}
        from vectra.api.recipes import Input
        yield Input("models/1.0", {reader.__name__}, "runtime")
""",
    )
    write_files(
        project.parent,
        {
            "top.sv": "module top; cell_model dut(); endmodule",
            "sources.yaml": (
                "filesets: {rtl: {add: [top.sv]}}\ntargets: {default: {filesets: [rtl]}}\n"
            ),
        },
    )
    ctx = catalog.prepare(locked_recipe(catalog, project), expected=RtlContext).context
    sources = rtl.sources(ctx)
    assert [path.name for path in sources.files] == ["cell.sv", "top.sv"]
    with trace_operations() as trace:
        models = rtl.sources(ctx, root=ctx.dependencies["models"])
        assert models.files == sources.files[:1]
    assert not trace.commands


@pytest.mark.conan_remote
def test_rtl_package_uses_flow_schema_for_model_sources(catalog: Catalog, tmp_path: Path) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text("""from tests.test_packaged_models import CustomModels
from vectra_rtl.recipes import RtlRecipe

class Models(RtlRecipe):
    name = "custom-models"
    version = "1.0"
    track_sources = False
    result = CustomModels
    artifacts = {"rtl/cell.sv": "cell.sv"}
""")
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl/sources.yaml").write_text(
        "filesets: {rtl: {add: [cell.sv]}}\ntargets: {default: {filesets: [rtl]}}\n"
    )
    (tmp_path / "cell.sv").write_text("module cell_model; endmodule")
    package = catalog.prepare(locked_recipe(catalog, path)).publish()
    assert package.interfaces["vectra.rtl"].version == "2.1"
    with pytest.raises(InvalidPackage, match=r"RtlSources expects 1\.0"):
        RtlSources(package)
    models = CustomModels(package)
    assert models.sources(catalog).files[0].name == "cell.sv"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(CustomModels, "version", "3.0")
        with pytest.raises(InvalidPackage, match=r"CustomModels expects 3\.0"):
            models.sources(catalog)


@pytest.mark.conan_remote
def test_working_tuple_respects_its_own_rtl_version(catalog: Catalog, tmp_path: Path) -> None:
    recipe = _library_recipe(
        tmp_path,
        """    from tests.test_packaged_models import CustomModels, TechnologyData
    result = (CustomModels, TechnologyData)
    artifacts = {"rtl/model.sv": "cell.sv"}
""",
    )
    (tmp_path / "cell.sv").write_text("module cell_model; endmodule")
    project = locked_recipe(catalog, recipe)
    ctx = catalog.prepare(project).context
    assert ctx.interface_type(ctx.package, RtlSources.id) is CustomModels
    assert source_list(catalog, project).files == (tmp_path / "cell.sv",)


@pytest.mark.conan_remote
def test_physical_only_library_contributes_no_models(catalog: Catalog, tmp_path: Path) -> None:
    library = _library_recipe(tmp_path / "lib", "    artifacts = {'cells.lef': 'cells.lef'}")
    (library.parent / "cells.lef").write_text("abstract")
    catalog.prepare(locked_recipe(catalog, library)).publish()
    root = tmp_path / "consumer"
    path = write_rtl_recipe(root, Ref("demo.test/1.0"), '    requires = ("demo.techlib/1.0",)\n')
    (root / "top.sv").write_text("module top; endmodule")
    (root / "sources.yaml").write_text(
        "filesets: {rtl: {add: [top.sv]}}\ntargets: {default: {filesets: [rtl]}}\n"
    )
    project = locked_recipe(catalog, path)
    assert source_list(catalog, project).files == (root / "top.sv",)
    context = catalog.prepare(project).context
    technology = context.dependencies.one(Technology)
    assert isinstance(technology, Technology)
    assert technology.file("cells.lef").read_text() == "abstract"
    assert technology.interface(TechnologyData).published_version == "2.1"


@pytest.mark.conan_remote
def test_declared_model_manifest_must_be_packaged(catalog: Catalog, tmp_path: Path) -> None:
    path = _library_recipe(tmp_path, '    external_names = frozenset({"rtl/sources.yaml"})\n')
    manifest = tmp_path / "rtl/sources.yaml"
    manifest.parent.mkdir()
    manifest.write_text("{}")
    execution = catalog.prepare(locked_recipe(catalog, path))
    with pytest.raises(InvalidPackage, match=r"rtl/sources\.yaml must be included"):
        execution.publish()
