"""Register directories in place, without Git, publication or metadata sidecars."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
import yaml  # type: ignore[import-untyped]

from tests.graph_helpers import Graph
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.install import install
from vectra._internal.packages.records import Ref
from vectra._internal.packages.workspace import Workspace
from vectra._internal.publication import PackageInput
from vectra._internal.rtl.inputs import source_list

pytestmark = pytest.mark.conan_remote


def local_package(directory: Path, name: str = "cpu") -> Ref:
    directory.mkdir(parents=True)
    (directory / f"{name}.sv").write_text(f"module {name}; endmodule\n")
    ref = Ref(f"soc.{name}.rtl/1.0")
    write_rtl_recipe(directory, ref)
    return ref


def test_add_directory_needs_no_git_cache_or_remote(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "existing cpu"
    ref = local_package(directory)
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    with patch("requests.sessions.Session.send", side_effect=AssertionError("Network")):
        workspace.add(directory)
        stamp = (directory / "conanfile.py").stat().st_mtime_ns
        workspace.add(directory)
        assert (directory / "conanfile.py").stat().st_mtime_ns == stamp
        assert workspace.members == {ref: directory}
        monkeypatch.chdir(workspace.path.parent)
        graph = Graph(catalog, ref)
        editable = graph.records[0]
        assert editable.is_editable and editable.source == directory
        assert not (directory / ".git").exists()
        assert not (directory / "record.json").exists()
        assert not (directory / "conandata.yml").exists()
        workspace.remove(directory)
    assert (directory / "cpu.sv").read_text() == "module cpu; endmodule\n"
    workspace.add(directory)


def test_native_recipe_reads_project_edits_without_sync(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    util = local_package(tmp_path / "util", "util")
    directory = tmp_path / "cpu"
    cpu = local_package(directory)
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    workspace.add(directory)
    workspace.add(tmp_path / "util")
    monkeypatch.chdir(workspace.path.parent)
    old = Graph(catalog, cpu)
    write_rtl_recipe(
        directory,
        cpu,
        f"    requires = ({str(util)!r},)\n    payload = {{'changed': True}}\n",
    )
    with patch("requests.sessions.Session.send", side_effect=AssertionError("Network")):
        graph = Graph(catalog, cpu)
        assert graph.requirements == (util,)
        assert graph.record.payload == {"changed": True}
        assert graph.consumers_first == (cpu, util)
    assert old.requirements == () and old.record.payload is None


@pytest.mark.parametrize("consumer_types", [("consumer",), ("rtl", "consumer")])
def test_local_source_and_missing_artifact_paths_come_from_recipe(
    catalog: Catalog,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    consumer_types: tuple[str, ...],
) -> None:
    directory = tmp_path / "cpu"
    ref = local_package(directory)
    write_rtl_recipe(
        directory,
        ref,
        "    outputs = {'timing': {'path': 'build/timing/result.lib', 'destination': 'cpu.lib'}}\n",
    )
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    workspace.add(directory)
    monkeypatch.chdir(workspace.path.parent)
    graph = Graph(catalog, ref)
    editable = graph.records[0]
    artifact = directory / "build/timing/result.lib"
    assert editable.source == directory and editable.files == {"cpu.lib": artifact}
    assert graph.info(ref).artifacts.published() == {"timing": ["cpu.lib"]}
    assert not artifact.exists()
    path = workspace.path.parent / "conanfile.py"
    path.write_text(
        "from vectra.api import PackageRecipe\nclass Consumer(PackageRecipe):\n"
        f"    pkg_types = {consumer_types!r}\n"
        "    name = 'soc.cpu.be'\n    version = '1.0'\n"
        f"    requires = '{ref}'\n"
    )
    project = locked_recipe(catalog, path)
    with pytest.raises(
        InvalidPackage, match=r"Missing artifact 'timing'.*build/timing/result\.lib"
    ):
        install(catalog, project)
    artifact.parent.mkdir(parents=True)
    artifact.write_text("library")
    assert graph.records[0].files["cpu.lib"].read_text() == "library"
    manifest = install(catalog, project)
    (entry,) = yaml.safe_load(manifest.read_text())["inputs"]["rtl"]
    assert (
        entry["name"] == ref.package_name
        and entry["pkg_types"] == ["rtl"]
        and "type" not in entry
        and "revision" not in entry
    )
    assert entry["artifacts"]["timing"] == [str(artifact)]


def test_native_add_preserves_an_existing_user_recipe(catalog: Catalog, tmp_path: Path) -> None:
    directory = tmp_path / "custom"
    directory.mkdir()
    recipe = directory / "conanfile.py"
    text = (
        "from conan import ConanFile\nclass Package(ConanFile):\n"
        '    name = "soc.cpu.rtl"\n    version = "1.0"\n'
    )
    recipe.write_text(text)
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    workspace.add(directory)
    assert recipe.read_text() == text
    assert workspace.members == {Ref("soc.cpu.rtl/1.0"): directory}


def test_editable_cannot_silently_return_cache_sources(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "cpu"
    ref = local_package(directory)
    source = catalog._client.cache_directory / "accidental-cache-source"
    write_rtl_recipe(
        directory, ref, f"    def layout(self):\n        self.folders.source = {str(source)!r}\n"
    )
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    workspace.add(directory)
    monkeypatch.chdir(workspace.path.parent)
    with pytest.raises(InvalidPackage, match="package storage"):
        Graph(catalog, ref)


def test_public_cache_location_respects_configured_storage(
    catalog: Catalog, tmp_path: Path
) -> None:
    assert catalog._client.cache_directory == catalog._client.home / "p"
    storage = tmp_path / "custom storage"
    (catalog._client.home / "global.conf").write_text(f"core.cache:storage_path={storage}\n")
    assert catalog._client.cache_directory == storage


def test_workspace_and_its_packages_can_move(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "environment"
    directory = root / "cpu"
    ref = local_package(directory)
    workspace = Workspace(catalog, root / "project/conanws.yml")
    workspace.add(directory)
    moved = tmp_path / "moved"
    root.rename(moved)
    workspace = Workspace(catalog, moved / "project/conanws.yml")
    monkeypatch.chdir(workspace.path.parent)
    assert workspace.members == {ref: moved / "cpu"}
    assert catalog.get_with_sources(ref).source == moved / "cpu"


def test_local_consumer_gets_editable_dependencies_automatically(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "cpu"
    ref = local_package(directory)
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    workspace.add(directory)
    monkeypatch.chdir(workspace.path.parent)
    root = PackageInput(Ref("soc.top.rtl/1.0"), pkg_types=("fixture",))
    graph = Graph(catalog, root, dependencies=(ref,))
    assert graph.records[0].source == directory


def test_workspace_requires_a_checked_in_recipe(catalog: Catalog, tmp_path: Path) -> None:
    directory = tmp_path / "cpu"
    directory.mkdir()
    source = directory / "cpu.sv"
    source.write_text("module cpu; endmodule\n")
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    with pytest.raises(InvalidPackage, match=r"requires a conanfile\.py"):
        workspace.add(directory)
    assert source.is_file()
    assert not (directory / "conanfile.py").exists()
    assert not workspace.path.exists()


def test_short_name_with_underscore_is_native_editable(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "cpu source"
    directory.mkdir()
    ref = Ref("shared.std_lib/1.0")
    write_rtl_recipe(directory, ref)
    workspace = Workspace(catalog, tmp_path / "project/conanws.yml")
    workspace.add(directory)
    assert workspace.members == {ref: directory}
    monkeypatch.chdir(workspace.path.parent)
    graph = Graph(
        catalog, PackageInput(Ref("soc.top.rtl/1.0"), pkg_types=("fixture",)), dependencies=(ref,)
    )
    installed = graph.records[0]
    assert installed.ref == ref and installed.source == directory
    assert installed.is_editable


def test_installed_directory_tracks_local_dft_output(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "dft"
    directory.mkdir()
    (directory / "conanfile.py").write_text(
        "from vectra.api import PackageRecipe\nclass Dft(PackageRecipe):\n"
        "    pkg_types = ('dft-rtl',)\n"
        "    name = 'soc.cpu.dft.output'\n    version = '1.0'\n"
        "    outputs = {'dft_rtl': {'directory': 'build/rtl'}}\n"
    )
    workspace = Workspace(catalog, tmp_path / "synth/conanws.yml")
    workspace.add(directory)
    monkeypatch.chdir(workspace.path.parent)
    path = workspace.path.parent / "conanfile.py"
    path.write_text(
        "from vectra.api import PackageRecipe\nclass Synth(PackageRecipe):\n"
        "    pkg_types = ('synth',)\n"
        "    name = 'soc.cpu.be'\n    version = '1.0'\n"
        "    requires = 'soc.cpu.dft.output/1.0'\n"
    )
    project = locked_recipe(catalog, path)
    with pytest.raises(InvalidPackage, match=r"Missing directory 'dft_rtl'.*build/rtl"):
        install(catalog, project)
    rtl = directory / "build/rtl"
    rtl.mkdir(parents=True)
    (rtl / "cpu.sv").touch()
    manifest = install(catalog, project)
    (entry,) = yaml.safe_load(manifest.read_text())["inputs"]["dft-rtl"]
    assert entry["artifacts"] == {"dft_rtl": [str(rtl)]}


def test_synthesis_inputs_follow_workspace_edits(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "synth"
    workspace = Workspace(catalog, project / "conanws.yml")
    for name in ("cpu", "dsp"):
        directory = tmp_path / name
        write_rtl_recipe(
            directory,
            Ref(f"soc.{name}.rtl/1.0"),
            "    pkg_types = ('rtl', 'hard-macro')\n",
        )
        (directory / f"{name}.sv").write_text(f"module {name}; endmodule\n")
        (directory / "sources.yaml").write_text(
            "filesets: {rtl: {add: ['*.sv']}}\ntargets: {custom: {filesets: [rtl]}}\n"
        )
        workspace.add(directory)
    monkeypatch.chdir(project)
    recipe = project / "conanfile.py"
    recipe.write_text(
        "from vectra.api import PackageRecipe\nclass Synth(PackageRecipe):\n"
        "    pkg_types = ('synth',)\n"
        "    name = 'soc.top.be.netlist'\n    version = '1.0'\n"
        "    def requirements(self):\n"
        "        self.build_input('soc.cpu.rtl/1.0')\n"
        "        self.build_input('soc.dsp.rtl/1.0')\n"
    )
    consumer = locked_recipe(catalog, recipe)
    output = Path("build/inputs")
    with trace_operations() as trace:
        install(catalog, consumer, output_dir=output)
    assert trace.installs == 1
    entries = yaml.safe_load((output / "inputs.yaml").read_text())["inputs"]["rtl"]
    assert len(entries) == trace.editable_reads == 2
    assert trace.recipe_reads == 0
    assert not (output / "rtl").exists()
    for entry in entries:
        name = Path(entry["source"]).name
        sources = source_list(catalog, consumer, input_name=entry["name"], target="custom")
        assert sources.files == (tmp_path / name / f"{name}.sv",)
    (tmp_path / "cpu/extra.sv").touch()
    sources = source_list(catalog, consumer, input_name="soc.cpu.rtl", target="custom")
    assert sources.files == (tmp_path / "cpu/cpu.sv", tmp_path / "cpu/extra.sv")
    assert not (project / ".vectra").exists()
