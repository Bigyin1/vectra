"""Resolve RTL models embedded in a component package or available on shared storage."""

from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_git import git_commit, git_repository, git_upstream, write_files
from tests.fixture_publication import publish
from tests.graph_helpers import Graph
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.errors import Conflict, InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.install import install
from vectra._internal.packages.records import Ref
from vectra._internal.packages.workspace import Workspace
from vectra._internal.publication import PackageInput
from vectra._internal.rtl.formats import file_list
from vectra._internal.rtl.inputs import source_list
from vectra.api.recipes import PackageRecipe
from vectra.testing import LocalServer

_TECH = Ref("demo.techlib.tech.library/1.0")


def _publish_techlib(catalog: Catalog, directory: Path, shared: Path) -> Ref:
    path = write_rtl_recipe(
        directory,
        _TECH,
        "    track_sources = False\n"
        "    pkg_types = ('rtl', 'techlib')\n"
        "    outputs = {\n"
        "        'support': 'rtl/support.sv',\n"
        f"        'rtl': {{'path': '{shared / 'stdcells.sv'}', 'external': True}},\n"
        f"        'gds': {{'path': '{shared / 'stdcells.gds'}', 'external': True}},\n"
        "    }\n",
    )
    rtl = directory / "rtl"
    rtl.mkdir()
    (rtl / "sources.yaml").write_text(f"""filesets:
  rtl:
    add: [support.sv, '{shared / "stdcells.sv"}']
    incdirs: ['{shared / "include"}']
targets: {{synth: {{filesets: [rtl]}}}}
""")
    (rtl / "support.sv").write_text("module support; endmodule\n")

    recipe = locked_recipe(catalog, path)
    return catalog.publish(recipe).ref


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
    assert set(yaml.safe_load(exported.read_text())["vectra"]["files"]) == {
        "rtl/sources.yaml",
        "rtl/support.sv",
    }

    reader = Catalog(conan_server.configure(tmp_path / "consumer-cache"))
    root = tmp_path / "consumer"
    path = write_rtl_recipe(
        root, Ref("demo.test/1.0"), '    requires = ("demo.techlib.tech.library/1.0",)\n'
    )
    (root / "top.sv").write_text("module top; stdcells cells(); endmodule\n")
    (root / "sources.yaml").write_text(
        "filesets: {rtl: {add: [top.sv]}}\ntargets: {synth: {filesets: [rtl]}}\n"
    )
    project = locked_recipe(reader, path)
    package = reader.get(techlib)
    assert package.pkg_types == ("rtl", "techlib")
    assert package.source is None
    assert package.files["rtl/0/stdcells.sv"] == shared / "stdcells.sv"
    assert package.files["gds/0/stdcells.gds"] == shared / "stdcells.gds"

    assert install(reader, project, output_dir=tmp_path) == tmp_path / "inputs.yaml"
    (entry,) = yaml.safe_load((tmp_path / "inputs.yaml").read_text())["inputs"]["techlib"]
    assert entry["source"] == str(package.files["rtl/sources.yaml"].parent)
    assert entry["artifacts"] == {
        "support": [str(package.files["rtl/support.sv"])],
        "rtl": [str(shared / "stdcells.sv")],
        "gds": [str(shared / "stdcells.gds")],
    }
    sources = source_list(reader, project, "top", exclude_macros=True, target="synth")
    assert sources.files == (
        package.files["rtl/support.sv"],
        shared / "stdcells.sv",
        root / "top.sv",
    )
    assert sources.incdirs == (shared / "include",)
    assert sources.macros == ()

    (shared / "stdcells.sv").unlink()
    with pytest.raises(InvalidPackage, match=r"Missing source path.*shared/stdcells\.sv"):
        source_list(reader, project, "top", target="synth")


@pytest.mark.conan_remote
@pytest.mark.parametrize("editable", [False, True], ids=["published", "partial-workspace"])
def test_rtl_batches_git_sources_and_packaged_models(
    conan_server: LocalServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, editable: bool
) -> None:
    env = Sandbox(conan_server, tmp_path / "inputs")
    fileset = "filesets: {rtl: {add: [%s]}}\ntargets: {synth: {filesets: [rtl]}}\n"
    soft = env.publish(
        env.package(
            Ref("demo.shared/1.0"),
            sources={
                "sources.yaml": fileset % "shared.sv",
                "shared.sv": "module shared; endmodule\n",
            },
        )
    )
    library = env.package(
        _TECH,
        files={
            "rtl/cells.sv": "module cells; endmodule\n",
            "rtl/sources.yaml": fileset % "cells.sv",
        },
    )
    library.pkg_types = ("rtl", "techlib")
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
    assert cold.source_clones == 1
    assert warm.source_clones == warm.recipe_downloads == warm.package_downloads == 0
    for trace in (cold, warm):
        assert [command[0] for command in trace.commands] == ["install"]


@pytest.mark.conan_remote
def test_packaged_manifest_takes_priority_over_git_for_rtl_input(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    producer = tmp_path / "producer"
    path = write_rtl_recipe(
        producer,
        Ref("models/1.0"),
        "    outputs = {'models': 'rtl/*'}\n",
    )
    write_files(
        producer,
        {
            "sources.yaml": "targets: {git_only: {}}\n",
            "rtl/sources.yaml": (
                "filesets: {rtl: {add: [model.sv]}}\ntargets: {sim: {filesets: [rtl]}}\n"
            ),
            "rtl/model.sv": "module model; endmodule\n",
        },
    )
    locked_recipe(catalog, path)
    git_upstream(git_repository(producer), tmp_path / "origin.git")
    published = catalog.publish(catalog.read_recipe(path))
    consumer = tmp_path / "consumer"
    recipe = write_rtl_recipe(consumer, Ref("chip/1.0"), "    requires = 'models/1.0'\n")
    (consumer / "sources.yaml").write_text(
        "targets: {check: {dependency_targets: {models: sim}}}\n"
    )
    project = locked_recipe(catalog, recipe)
    packaged = catalog.get(published.ref).files["rtl/sources.yaml"].parent
    _check_model_root(catalog, project, packaged)
    workspace = Workspace(catalog, consumer / "conanws.yml")
    workspace.add(producer)
    monkeypatch.chdir(consumer)
    _check_model_root(catalog, project, producer / "rtl")


def _check_model_root(catalog: Catalog, project: PackageRecipe, root: Path) -> None:
    (entry,) = yaml.safe_load(install(catalog, project).read_text())["inputs"]["rtl"]
    assert entry["source"] == str(root)
    assert source_list(catalog, project, input_name="models").files == (root / "model.sv",)
    assert source_list(catalog, project).files == (root / "model.sv",)


@pytest.mark.conan_remote
def test_technology_library_models_can_come_from_git(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = tmp_path / "checkout"
    directory = checkout / "technology"
    gds = write_files(tmp_path / "nfs", {"layout.gds": "layout"})["layout.gds"]
    path = write_rtl_recipe(
        directory,
        _TECH,
        "    pkg_types = ('rtl', 'techlib')\n"
        "    outputs = {'timing': 'timing.lib', "
        f"'layout': {{'path': '{gds}', 'external': True}}}}\n",
    )
    model = "module cells; endmodule\n"
    write_files(
        directory,
        {
            "sources.yaml": (
                "filesets: {rtl: {add: [rtl/cells.sv]}}\ntargets: {synth: {filesets: [rtl]}}\n"
            ),
            "rtl/cells.sv": model,
            "timing.lib": "timing",
        },
    )
    locked_recipe(catalog, path)
    git_upstream(git_repository(checkout), tmp_path / "origin.git")
    published = catalog.publish(catalog.read_recipe(path))
    git_commit(checkout, {"technology/rtl/cells.sv": "module edited; endmodule\n"}, push=True)

    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    record = reader.get(published.ref)
    assert record.has_source and record.source is None
    assert record.files["timing.lib"].read_text() == "timing"
    assert record.files["layout/0/layout.gds"] == gds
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
            "    pkg_types = ('rtl', 'hard-macro')\n",
            id="rtl",
        ),
        pytest.param(
            "demo.sram.mem.result/1.0",
            "    track_sources = False\n    pkg_types = ('rtl', 'compiled-memory')\n",
            id="memory",
        ),
    ],
)
def test_primary_pins_its_technology_library_from_its_lockfile(
    catalog: Catalog, tmp_path: Path, coordinates: str, fields: str
) -> None:
    shared = tmp_path / "shared-old"
    write_files(shared, {"stdcells.sv": "module cells; endmodule", "stdcells.gds": "layout"})
    original = _publish_techlib(catalog, tmp_path / "old-library", shared)
    path = write_rtl_recipe(
        tmp_path / "project",
        Ref(coordinates),
        fields + "    requires = ('demo.techlib.tech.library/1.0',)\n",
    )
    source_dir = path.parent / "rtl" if "COMPILED_MEMORY" in fields else path.parent
    source_dir.mkdir(exist_ok=True)
    (source_dir / "sources.yaml").write_text("targets: {synth: {tops: [design]}}\n")
    recipe = locked_recipe(catalog, path)
    if recipe.track_sources:
        git_upstream(git_repository(path.parent), tmp_path / "origin.git")
    library = PackageInput(Ref("demo.techlib.tech.library/2.0"), pkg_types=("rtl", "techlib"))
    newer = publish(catalog, FIXTURE_RECIPE, library).ref
    assert original != newer

    primary = catalog.publish(recipe)

    assert tuple(record.ref for record in Graph(catalog, primary.ref).dependencies()) == (original,)
    with pytest.raises(Conflict):
        Graph(
            catalog,
            PackageInput(Ref("demo.consumer/1.0"), pkg_types=("fixture",)),
            dependencies=(primary.ref, newer),
        )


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
        Ref("demo.memory.mem.result/1.0"),
        "    track_sources = False\n"
        "    pkg_types = ('rtl', 'compiled-memory')\n"
        '    outputs = "outputs.yaml"\n',
    )
    (path.parent / "rtl").mkdir()
    (path.parent / "rtl/sources.yaml").write_text(f"""filesets:
  rtl: {{add: ['{model}'], incdirs: ['{compiled}']}}
targets:
  synth:
    filesets: [rtl]
    defines: [MEMORY_SYNTH]
    tops: [memory]
""")
    recipe = locked_recipe(catalog, path)
    outputs = path.parent / "outputs.yaml"
    (path.parent / "other.yaml").write_text("targets: {synth: {tops: [other]}}\n")
    outputs.write_text("artifacts: {rtl: {path: other.yaml, destination: rtl/sources.yaml}}")
    with pytest.raises(
        InvalidPackage, match=r"Publication must use the declared rtl/sources\.yaml"
    ):
        catalog.publish(recipe)
    outputs.write_text(
        f"artifacts: {{rtl: {{path: {model}, external: true, destination: rtl/sources.yaml}}}}"
    )
    with pytest.raises(InvalidPackage, match=r"rtl/sources\.yaml must be included"):
        catalog.publish(recipe)

    outputs.write_text(f"artifacts: {{rtl: {{path: {model}, external: true}}}}")
    published = catalog.publish(recipe)
    assert set(published.file_names) == {"rtl/0/model.sv", "rtl/sources.yaml"}
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    top = write_rtl_recipe(
        tmp_path / "consumer", Ref("demo.top/1.0"), '    requires = "demo.memory.mem.result/1.0"\n'
    )
    inputs = install(reader, locked_recipe(reader, top))
    assert yaml.safe_load(inputs.read_text())["inputs"]["compiled-memory"][0]["artifacts"] == {
        "rtl": [str(model)]
    }
    sources = source_list(reader, published.ref, target="synth")
    assert sources.files == (model,)
    assert sources.tops == ("memory",)
    assert sources.defines == ("MEMORY_SYNTH",)
    assert sources.incdirs == (compiled,)

    model.write_text("module other; endmodule\n")
    assert source_list(reader, published.ref, target="synth").tops == ("memory",)


def _publish_designware(catalog: Catalog, directory: Path, *, track_sources: bool) -> None:
    path = write_rtl_recipe(
        directory,
        Ref("demo.designware/1.0"),
        f"    track_sources = {track_sources}\n"
        """
    def source_variables_hook(self, root):
        from subprocess import check_output
        from sys import executable

        if not (root / "sources.yaml").is_file():
            raise ValueError(f"Wrong manifest directory: {root}")
        command = "import os; print(os.environ['VECTRA_TEST_DC_HOME'])"
        home = check_output([executable, "-c", command], text=True).strip()
        return {"VECTRA_TEST_EDA_HOME": home}
""",
    )
    manifest = "sources.yaml" if track_sources else "rtl/sources.yaml"
    write_files(
        directory,
        {
            manifest: (
                "filesets:\n  rtl:\n    vlibs: ['${VECTRA_TEST_EDA_HOME}/models']\n"
                "targets: {synth: {filesets: [rtl]}}\n"
            )
        },
    )
    recipe = locked_recipe(catalog, path)
    if track_sources:
        git_upstream(git_repository(directory), directory.parent / "designware.git")
    published = catalog.publish(recipe)
    assert published.has_source is track_sources
    assert published.file_names == (() if track_sources else ("rtl/sources.yaml",))


@pytest.mark.conan_remote
@pytest.mark.parametrize("track_sources", [True, False], ids=["git", "package"])
def test_thin_verilog_library_prepares_its_own_path_variables(
    catalog: Catalog,
    conan_server: LocalServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    track_sources: bool,
) -> None:
    monkeypatch.delenv("VECTRA_TEST_DC_HOME", raising=False)
    _publish_designware(catalog, tmp_path / "designware", track_sources=track_sources)
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    root = tmp_path / "consumer"
    path = write_rtl_recipe(root, Ref("demo.soc/1.0"), '    requires = ("demo.designware/1.0",)\n')
    write_files(
        root,
        {
            "sources.yaml": (
                "filesets:\n  rtl:\n    add: [top.sv]\n"
                "    vlibs: ['${VECTRA_TEST_EDA_HOME}/models']\n"
                "targets: {synth: {filesets: [rtl]}}\n"
            ),
            "top.sv": "module top; leaf dut(); endmodule\n",
            "models/local.v": "module local_model; endmodule\n",
        },
    )
    monkeypatch.setenv("VECTRA_TEST_EDA_HOME", str(root))
    recipe = locked_recipe(reader, path)
    with trace_operations() as trace:
        (dw,) = yaml.safe_load(install(reader, recipe).read_text())["inputs"]["rtl"]
    assert trace.source_clones == int(track_sources)
    assert (Path(dw["source"]) / "sources.yaml").is_file()
    assert not (Path(dw["source"]) / "models").exists()

    for worker in ("worker-a", "worker-b"):
        installation = tmp_path / worker
        write_files(installation, {"models/leaf.v": "module leaf; endmodule\n"})
        monkeypatch.setenv("VECTRA_TEST_DC_HOME", str(installation))
        sources = source_list(reader, recipe, "top", target="synth")
        assert sources.files == (root / "top.sv",)
        assert sources.vlibs == (installation / "models", root / "models")
        assert sources.package_files == ()
        selected = source_list(reader, recipe, input_name="demo.designware", target="synth")
        assert file_list(selected) == f"-y {installation}/models\n"

    workspace = Workspace(reader, tmp_path / "workspace/conanws.yml")
    workspace.add(tmp_path / "designware")
    monkeypatch.chdir(workspace.path.parent)
    recipe = locked_recipe(reader, path)
    assert source_list(reader, recipe, "top", target="synth").vlibs == sources.vlibs


def _publish_generated_rtl(catalog: Catalog, producer: Path) -> None:
    path = write_rtl_recipe(
        producer,
        Ref("demo.controller/1.0"),
        '    outputs = {"registers": {"directory": "generated"}}\n',
    )
    write_files(
        producer,
        {
            ".gitignore": "generated/\n",
            "core.sv": "module core; registers r(); endmodule\n",
            "sources.yaml": """filesets:
  rtl:
    add: ['${PACKAGE_ROOT}/generated/*.sv', core.sv]
    incdirs: ['${PACKAGE_ROOT}/generated/include']
targets: {synth: {filesets: [rtl]}}
""",
        },
    )
    recipe = locked_recipe(catalog, path)
    git_upstream(git_repository(producer), producer.parent / "controller.git")
    with pytest.raises(InvalidPackage, match="No paths match add glob"):
        source_list(catalog, recipe)
    rtl = "module registers; endmodule\n"
    generated = write_files(
        producer,
        {
            "generated/regs.sv": rtl,
            "generated/include/defs.svh": "`define WIDTH 8\n",
        },
    )["generated/regs.sv"]
    local = source_list(catalog, recipe)
    assert local.files == (generated, producer / "core.sv")
    assert local.incdirs == (producer / "generated/include",)
    catalog.publish(recipe)
    generated.write_text("// workspace variant\n")


@pytest.mark.conan_remote
def test_git_rtl_uses_generated_package_outputs(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    producer = tmp_path / "controller"
    monkeypatch.setenv("PACKAGE_ROOT", str(tmp_path / "wrong"))
    _publish_generated_rtl(catalog, producer)
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    consumer = tmp_path / "soc"
    path = write_rtl_recipe(
        consumer, Ref("demo.soc/1.0"), '    requires = ("demo.controller/1.0",)\n'
    )
    write_files(
        consumer,
        {
            "sources.yaml": (
                "filesets: {rtl: {add: [top.sv]}}\ntargets: {synth: {filesets: [rtl]}}\n"
            ),
            "top.sv": "module top; core dut(); endmodule\n",
        },
    )
    project = locked_recipe(reader, path)
    (entry,) = yaml.safe_load(install(reader, project).read_text())["inputs"]["rtl"]
    checkout = Path(entry["source"])
    (folder,) = map(Path, entry["artifacts"]["registers"])
    assert not (checkout / "generated").exists()
    assert (folder / "regs.sv").read_text() == "module registers; endmodule\n"
    selected = source_list(reader, project, input_name="demo.controller")
    assert selected.files == (folder / "regs.sv", checkout / "core.sv")
    assert selected.incdirs == (folder / "include",)
    assert source_list(reader, project).files == (*selected.files, consumer / "top.sv")

    workspace = Workspace(reader, tmp_path / "workspace/conanws.yml")
    workspace.add(producer)
    monkeypatch.chdir(workspace.path.parent)
    project = locked_recipe(reader, path)
    assert source_list(reader, project, input_name="demo.controller").files == (
        producer / "generated/regs.sv",
        producer / "core.sv",
    )
