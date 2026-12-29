"""Exercise native Conan scopes through Vectra's CLI and an isolated registry."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]
from typer.testing import CliRunner

from tests.fixture_git import git_repository, git_upstream
from tests.fixture_publication import create_lockfile as editable_lock
from tests.helpers import write_rtl_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.errors import CatalogError, InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.install import install
from vectra._internal.packages.records import Record, Ref
from vectra._internal.rtl.inputs import source_list
from vectra.testing import LocalServer
from vectra.tools.main import app

pytestmark = pytest.mark.conan_remote
_MANIFEST = """\
filesets: {rtl: ['*.sv']}
targets:
  export: {filesets: [rtl]}
"""


def _command(catalog: Catalog, project: Path, *args: str) -> str:
    result = CliRunner().invoke(
        app, ["--conan-home", str(catalog._client.home), *args, "--recipe", str(project)]
    )
    assert result.exit_code == 0, (result.output, result.exception)
    return result.stdout.strip()


def _rtl(env: Sandbox, name: str, *dependencies: str, manifest: str = _MANIFEST) -> None:
    env.publish(
        env.package(
            Ref(f"demo.{name}/1.0"),
            sources={
                "sources.yaml": manifest,
                f"{name}.sv": f"module {name}; endmodule\n",
            },
            files={"result": name},
        ),
        dependencies=tuple(Ref(f"demo.{dep}/1.0") for dep in dependencies),
    )


def _stage(env: Sandbox, name: str, declarations: str) -> Path:
    folder = env.root / name
    folder.mkdir()
    path = folder / "conanfile.py"
    path.write_text(
        "from vectra.api import PackageRecipe\nclass Stage(PackageRecipe):\n"
        "    pkg_types = ('dft-rtl',)\n"
        f"    name = 'demo.{name}'\n    version = '1.0'\n"
        "    outputs = {'result': 'result.txt'}\n" + declarations
    )
    (folder / "result.txt").write_text(name)
    env.catalog.lock(path)
    return path


@pytest.mark.parametrize(
    "declaration",
    [
        "    requires = 'demo.core/[>=1 <2]'",
        "    def requirements(self):\n        self.requires('demo.core/[>=1 <2]')",
        "    def requirements(self):\n        self.build_input('demo.core/[>=1 <2]')",
        "    test_requires = 'demo.core/[>=1 <2]'",
    ],
)
def test_host_inputs_require_exact_versions(
    conan_server: LocalServer, tmp_path: Path, declaration: str
) -> None:
    env = Sandbox(conan_server, tmp_path)
    _rtl(env, "core")
    recipe = env.catalog.read_recipe(_stage(env, "consumer", declaration))
    with pytest.raises(InvalidPackage, match=r"demo\.core/\[>=1 <2\]"):
        env.catalog.resolve(recipe, dev=True)


def test_browse_published_requirements_without_installing(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    _rtl(env, "core")
    _rtl(env, "vip")
    path = _stage(
        env,
        "board.reports.summary",
        "    test_requires = 'demo.vip/1.0'\n"
        "    def requirements(self):\n"
        "        self.build_input('demo.core/1.0')\n",
    )
    published = env.catalog.publish(env.catalog.read_recipe(path))
    home = env.new_catalog()._client.home
    common = ["--conan-home", str(home)]
    query = ["requirements", str(published.ref.without_revision()), "--json"]
    with trace_operations() as trace:
        assert CliRunner().invoke(app, [*common, "--no-remote", *query]).exit_code == 1
        assert trace.recipe_downloads == 0
        remote = CliRunner().invoke(app, [*common, "--remote", conan_server.remote, *query])
        assert remote.exit_code == 0, remote.output
        result = json.loads(remote.stdout)
        assert result["ref"] == str(published.ref)
        assert result["artifacts"] == {"result": ["result.txt"]}
        (core,) = result["requires"]
        assert core.startswith("demo.core/1.0#")
        assert trace.recipe_downloads == 1
        assert CliRunner().invoke(app, [*common, "--no-remote", *query]).stdout == remote.stdout
        leaf = CliRunner().invoke(
            app, [*common, "--remote", conan_server.remote, "requirements", core, "--json"]
        )
        assert json.loads(leaf.stdout) == {
            "ref": core,
            "pkg_types": ["rtl"],
            "requires": [],
            "artifacts": {"result": ["result"]},
        }
        assert trace.recipe_downloads == 2
        assert trace.installs == trace.package_downloads == trace.source_clones == 0


def _publish_bundle(
    catalog: Catalog, tmp_path: Path, outputs: dict[str, object]
) -> tuple[Record, Path]:
    producer = tmp_path / "conanfile.py"
    producer.write_text(
        "from vectra.api import PackageRecipe\nclass Bundle(PackageRecipe):\n"
        "    pkg_types = ('fixture',)\n"
        "    name = 'lab.bundle'\n    version = '1.0'\n"
        f"    outputs = {outputs!r}\n"
    )
    catalog.lock(producer)
    published = catalog.publish(catalog.read_recipe(producer))
    consumer = write_rtl_recipe(
        tmp_path / "consumer", Ref("lab.consumer/1.0"), "    requires = 'lab.bundle/1.0'\n"
    )
    catalog.lock(consumer)
    return published, consumer


def test_tree_and_package_search_share_published_artifacts(
    catalog: Catalog, tmp_path: Path
) -> None:
    library = tmp_path / "cells.lib"
    library.write_text("external")
    outputs: dict[str, object] = {
        "library": {"path": str(library), "external": True},
        "reports": "*.txt",
        "models": {"directory": "rtl"},
        "optional": {"path": "*.csv", "required": False},
    }
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "model.v").touch()
    for name in ("b.txt", "a.txt"):
        (tmp_path / name).touch()
    published, consumer = _publish_bundle(catalog, tmp_path, outputs)
    library.unlink()  # Inspecting published metadata must work without the external mount.
    with trace_operations() as trace:
        tree = json.loads(_command(catalog, consumer, "tree", "--json"))
        result = CliRunner().invoke(
            app,
            [
                "--conan-home",
                str(catalog._client.home),
                "--no-remote",
                "requirements",
                str(published.ref),
                "--json",
            ],
        )
    assert result.exit_code == 0, result.output
    (node,) = tree["root"]["children"]
    expected = {
        "library": [str(library)],
        "reports": ["a.txt", "b.txt"],
        "models": {"directory": "rtl"},
        "optional": [],
    }
    assert node["artifacts"] == expected
    assert json.loads(result.stdout)["artifacts"] == expected
    assert (
        trace.recipe_downloads
        == trace.installs
        == trace.package_downloads
        == trace.source_clones
        == 0
    )

    with pytest.raises(InvalidPackage, match="Missing artifact 'library'"):
        install(catalog, catalog.read_recipe(consumer))


def test_install_checks_shared_artifact_paths_once(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = tmp_path / "cells.lib"
    library.touch()
    (tmp_path / "core.sv").touch()
    external = {"path": str(library), "external": True}
    published, consumer = _publish_bundle(
        catalog,
        tmp_path,
        {"rtl": "core.sv", "model": "core.sv", "timing": external, "library": external},
    )
    core = published.files["core.sv"]
    checks: list[Path] = []
    is_file = Path.is_file

    def track(path: Path) -> bool:
        if path in (core, library):
            checks.append(path)
        return is_file(path)

    monkeypatch.setattr(Path, "is_file", track)
    manifest = install(catalog, catalog.read_recipe(consumer))
    (entry,) = yaml.safe_load(manifest.read_text())["inputs"]["fixture"]
    assert entry["artifacts"] == {
        "rtl": [str(core)],
        "model": [str(core)],
        "library": [str(library)],
        "timing": [str(library)],
    }
    assert checks.count(core) == checks.count(library) == 1


def _publish_complete_macro(env: Sandbox) -> None:
    manifest = _MANIFEST + "  synth: {filesets: [rtl]}\n"
    _rtl(env, "base", manifest=manifest)
    _rtl(env, "core", "base", manifest=manifest)
    recipe = write_rtl_recipe(
        env.root / "cpu",
        Ref("demo.cpu/1.0"),
        """    pkg_types = ("rtl", "hard-macro")
    track_sources = False
    outputs = {"rtl": {"directory": "rtl"}}

    def requirements(self):
        self.build_input("demo.core/1.0")
""",
    )
    env.catalog.lock(recipe)

    # The producer prepares the portable bundle before publication.
    rtl = recipe.parent / "rtl"
    rtl.mkdir()
    inputs = _command(env.catalog, recipe, "rtl", "sources", "--input", "demo.core", "-t", "synth")
    files = list(map(Path, inputs.splitlines()))
    for path in files:
        shutil.copyfile(path, rtl / path.name)
    (rtl / "cpu.sv").write_text("module cpu; core u_core(); endmodule\n")
    names = [path.name for path in files] + ["cpu.sv"]
    (rtl / "sources.f").write_text("\n".join(names) + "\n")
    env.catalog.publish(env.catalog.read_recipe(recipe))


def test_dft_reads_complete_macro_rtl_without_its_build_inputs(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    _publish_complete_macro(env)
    dft = _stage(
        env,
        "cpu.dft.output",
        "    def requirements(self):\n        self.build_input('demo.cpu/1.0')\n",
    )
    reader = env.new_catalog()
    with trace_operations() as trace:
        manifest = Path(_command(reader, dft, "install"))
        groups = yaml.safe_load(manifest.read_text())["inputs"]
        (cpu,) = groups["rtl"]
        assert groups == {"rtl": [cpu], "hard-macro": [cpu]}
        assert cpu["name"] == "demo.cpu" and cpu["direct"] and cpu["scope"] == "build"
        assert "source" not in cpu
        (folder,) = cpu["artifacts"]["rtl"]
        rtl = Path(folder)
        assert rtl.is_relative_to(reader._client.home)
        assert not (rtl / "sources.yaml").exists()
    assert trace.package_downloads == 1
    assert trace.source_clones == 0

    names = (rtl / "sources.f").read_text().splitlines()
    assert names == ["base.sv", "core.sv", "cpu.sv"]
    assert all((rtl / name).is_file() for name in names)
    if compiler := shutil.which("verilator"):
        subprocess.run(  # noqa: S603
            [compiler, "--lint-only", "--top-module", "cpu", "-f", "sources.f"],
            cwd=rtl,
            check=True,
        )


def test_rtl_targets_follow_the_consumer_graph_without_an_inputs_file(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    _rtl(env, "base", manifest="targets: {sim: {tops: [tb]}, synth: {}}\n")
    _rtl(env, "core", "base")
    _rtl(env, "vip")
    recipe = _stage(
        env,
        "report",
        "    requires = 'demo.core/1.0'\n    test_requires = 'demo.vip/1.0'\n",
    )
    reader = env.new_catalog()
    snapshot = recipe.parent / ".vectra/inputs.yaml"
    args = ("rtl", "targets", "--json", "--input")
    result = json.loads(_command(reader, recipe, *args, "demo.base"))
    assert result["ref"].startswith("demo.base/1.0#")
    assert result["targets"] == {"sim": ["tb"], "synth": []}
    assert not snapshot.exists()

    snapshot.parent.mkdir(exist_ok=True)
    stale = "inputs: {rtl: [{name: demo.base, ref: demo.base/0.1, source: /stale}]}\n"
    snapshot.write_text(stale)
    assert json.loads(_command(reader, recipe, *args, "demo.base")) == result
    assert snapshot.read_text() == stale

    missing = CliRunner().invoke(
        app, ["--conan-home", str(reader._client.home), *args, "demo.vip", "--recipe", str(recipe)]
    )
    assert missing.exit_code == 1
    assert "Expected one input named demo.vip, found 0" in missing.output
    vip = json.loads(_command(reader, recipe, *args, "demo.vip", "--dev"))
    assert vip["targets"] == {"export": []}


def test_invalid_dependency_sources_yaml_fails_instead_of_stopping_traversal(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    _rtl(env, "broken", manifest="targets: [")
    project = _stage(env, "report", "    requires = 'demo.broken/1.0'\n")
    (project.parent / "sources.yaml").write_text("targets: {report: {}}\n")
    reader = env.new_catalog()
    with pytest.raises(InvalidPackage, match=r"Invalid source manifest .*sources\.yaml"):
        source_list(reader, reader.read_recipe(project))


def test_rtl_input_through_non_rtl_package_keeps_its_own_subtree(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    _rtl(env, "base")
    _rtl(env, "core", "base")
    _rtl(env, "other")
    bundle = _stage(env, "bundle", "    requires = 'demo.core/1.0'\n")
    env.catalog.publish(env.catalog.read_recipe(bundle))
    project = _stage(
        env,
        "report",
        "    requires = ('demo.bundle/1.0', 'demo.base/1.0', 'demo.other/1.0')\n",
    )
    reader = env.new_catalog()
    manifest = Path(_command(reader, project, "install"))
    entries = yaml.safe_load(manifest.read_text())["inputs"]["rtl"]
    names = [entry["name"] for entry in entries]
    assert names.index("demo.base") < names.index("demo.core")
    assert len(entries) == 3
    assert {item["name"]: item["direct"] for item in entries} == {
        "demo.base": True,
        "demo.core": False,
        "demo.other": True,
    }
    (project.parent / "sources.yaml").write_text("targets: {report: {}}\n")
    implicit = _command(reader, project, "rtl", "sources")
    assert {Path(p).name for p in implicit.splitlines()} == {"other.sv", "base.sv"}
    with pytest.raises(InvalidPackage, match=r"demo\.bundle.*no sources\.yaml"):
        source_list(reader, reader.read_recipe(project), input_name="demo.bundle")
    files = _command(reader, project, "rtl", "sources", "--input", "demo.core")
    assert [Path(path).name for path in files.splitlines()] == ["base.sv", "core.sv"]


def test_private_rtl_is_available_to_dft_but_skipped_for_its_consumer(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    _rtl(env, "base")
    _rtl(env, "core", "base")
    _rtl(env, "vip")
    dft = _stage(
        env,
        "cpu.dft.output",
        "    test_requires = 'demo.vip/1.0'\n"
        "    def requirements(self):\n"
        "        self.build_input('demo.core/1.0')\n",
    )
    assert "demo.vip" in (dft.parent / "conan.lock").read_text()
    reader = env.new_catalog()
    with trace_operations() as trace:
        files = _command(reader, dft, "rtl", "sources", "--input", "demo.core")
    assert [Path(f).name for f in files.splitlines()] == ["base.sv", "core.sv"]
    assert trace.installs == 1 and trace.package_downloads == trace.source_clones == 2

    _check_dev_inputs(reader, dft)
    record = env.catalog.publish(env.catalog.read_recipe(dft))
    metadata = env.catalog._client.cache_path(str(record.ref)) / "conandata.yml"
    assert "demo.vip" not in metadata.read_text()
    assert "demo.core" in metadata.read_text()
    synthesis = _stage(env, "cpu.be.netlist", "    requires = 'demo.cpu.dft.output/1.0'\n")
    assert "demo.vip" not in (synthesis.parent / "conan.lock").read_text()
    with trace_operations() as downstream:
        path = _command(env.new_catalog(), synthesis, "install", "--dev")
    groups = yaml.safe_load(Path(path).read_text())["inputs"]
    assert list(groups) == ["dft-rtl"]
    assert groups["dft-rtl"][0]["scope"] == "runtime"
    assert downstream.recipe_downloads == 3
    assert downstream.package_downloads == 1 and downstream.source_clones == 0


def _check_dev_inputs(reader: Catalog, dft: Path) -> None:
    recipe = reader.read_recipe(dft)
    regular = reader.resolve(recipe)
    development = reader.resolve(recipe, dev=True)
    assert regular.root.pref.package_id
    assert regular.root.pref.package_id == development.root.pref.package_id
    assert "demo.vip" not in _command(reader, dft, "tree")
    tree = _command(reader, dft, "tree", "--dev")
    assert "demo.core/1.0 [build]" in tree and "demo.vip/1.0 [dev]" in tree
    assert "demo.base/1.0 [runtime]" in tree
    assert _command(reader, dft, "rtl", "sources", "--input", "demo.vip", "--dev").endswith(
        "vip.sv"
    )
    path = Path(_command(reader, dft, "install", "--dev"))
    rtl = yaml.safe_load(path.read_text())["inputs"]["rtl"]
    assert {item["name"]: item["scope"] for item in rtl if item["direct"]} == {
        "demo.core": "build",
        "demo.vip": "dev",
    }
    _command(reader, dft, "install")
    rtl = yaml.safe_load(path.read_text())["inputs"]["rtl"]
    assert [(item["name"], item["direct"]) for item in rtl] == [
        ("demo.base", False),
        ("demo.core", True),
    ]


def test_simulator_vendor_selects_transitive_models(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    models = env.package(
        Ref("demo.models/1.0"),
        sources={
            "sources.yaml": """\
filesets:
  models:
    select:
      flags.eda_vendor:
        cadence: [cadence.sv]
        synopsys: [synopsys.sv]
        verilator: [verilator.sv]
        default: [generic.sv]
targets:
  export:
    filesets: [models]
    select:
      flags.tool:
        slang: {defines: [SLANG]}
        default: {}
""",
            "cadence.sv": "module cell_model; endmodule",
            "synopsys.sv": "module cell_model; endmodule",
            "verilator.sv": "module cell_model; endmodule",
            "generic.sv": "`ifdef SLANG\nmodule cell_model; endmodule\n`endif\n",
        },
    )
    env.publish(models)
    _rtl(env, "core", "models")
    top = write_rtl_recipe(tmp_path, Ref("demo.top/1.0"), "    requires = 'demo.core/1.0'\n")
    (tmp_path / "sources.yaml").write_text(
        "filesets: {tb: [tb.sv]}\ntargets: {sim: {filesets: [tb], tops: [tb]}}\n"
    )
    (tmp_path / "tb.sv").write_text("module tb; cell_model cell0(); endmodule\n")
    env.catalog.lock(top)
    reader = env.new_catalog()
    listing = _command(reader, top, "rtl", "sources")
    assert "generic.sv" in listing and "SLANG" not in listing
    assert "Slang check passed" in _command(reader, top, "slang")
    for tool, vendor in (("xcelium", "cadence"), ("vcs", "synopsys"), ("verilator", "verilator")):
        folder = Path(_command(reader, top, tool, "sim", "--setup-only"))
        files = json.loads((folder / "edam.json").read_text())["files"]
        assert [Path(f["name"]).name for f in files] == [f"{vendor}.sv", "core.sv", "tb.sv"]


def test_dev_rtl_keeps_its_runtime_graph_and_uses_simulator_defaults(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    _rtl(env, "shared")
    _rtl(env, "helper")
    _rtl(env, "vip", "helper", "shared")
    top = write_rtl_recipe(
        tmp_path,
        Ref("demo.top/1.0"),
        "    requires = 'demo.shared/1.0'\n"
        "    def build_requirements(self):\n"
        "        self.test_requires('demo.vip/1.0')\n",
    )
    (tmp_path / "sources.yaml").write_text(
        "filesets: {rtl: [top.sv]}\ntargets: {sim: {filesets: [rtl], tops: [top]}}\n"
    )
    (tmp_path / "top.sv").write_text("module top; vip dut(); endmodule\n")
    env.catalog.lock(top)
    reader = env.new_catalog()
    normal = _command(reader, top, "rtl", "sources", "-t", "sim")
    assert [Path(f).name for f in normal.splitlines()] == ["shared.sv", "top.sv"]
    dev = _command(reader, top, "rtl", "sources", "-t", "sim", "--dev")
    files = [Path(f).name for f in dev.splitlines()]
    assert sorted(files) == ["helper.sv", "shared.sv", "top.sv", "vip.sv"]
    assert files.index("helper.sv") < files.index("vip.sv") < files.index("top.sv")
    manifest = Path(_command(reader, top, "install", "--dev"))
    entries = yaml.safe_load(manifest.read_text())["inputs"]["rtl"]
    assert [item["name"] for item in entries] == [
        f"demo.{Path(f).stem}" for f in dev.splitlines()[:-1]
    ]
    assert {item["name"]: item["scope"] for item in entries} == {
        "demo.shared": "runtime",
        "demo.helper": "dev",
        "demo.vip": "dev",
    }
    assert "passed" in _command(reader, top, "slang", "--dev")
    for tool in ("xcelium", "vcs"):
        args = (tool, "sim", "--setup-only")
        folder = Path(_command(reader, top, *args))
        assert "vip.sv" in (folder / "edam.json").read_text()
        _command(reader, top, *args, "--no-dev")
        assert "vip.sv" not in (folder / "edam.json").read_text()


def test_private_edges_of_editable_dependency_stay_private(
    conan_server: LocalServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = Sandbox(conan_server, tmp_path)
    _rtl(env, "hidden")
    _rtl(env, "shared")
    for name, fields in (
        (
            "block",
            "    def requirements(self):\n"
            "        self.build_input('demo.hidden/1.0')\n"
            "        self.requires('demo.shared/1.0', visible=False)\n",
        ),
        ("top", "    requires = ('demo.block/1.0', 'demo.shared/1.0')\n"),
    ):
        directory = tmp_path / name
        write_rtl_recipe(directory, Ref(f"demo.{name}/1.0"), fields)
        (directory / "sources.yaml").write_text(_MANIFEST)
        (directory / f"{name}.sv").write_text(f"module {name}; endmodule\n")
    workspace = env.catalog.workspace(tmp_path / "top/conanws.yml")
    workspace.add(tmp_path / "block")
    monkeypatch.chdir(tmp_path / "top")
    editable_lock(env.catalog, tmp_path / "top")
    top = tmp_path / "top/conanfile.py"
    files = _command(env.catalog, top, "rtl", "sources", "--dev")
    assert sorted(Path(f).name for f in files.splitlines()) == ["block.sv", "shared.sv", "top.sv"]
    tree = _command(env.catalog, top, "tree", "--dev")
    assert "demo.hidden" not in tree and tree.count("demo.shared") == 1
    manifest = Path(_command(env.catalog, top, "install", "--dev"))
    rtl = yaml.safe_load(manifest.read_text())["inputs"]["rtl"]
    assert {item["name"] for item in rtl} == {"demo.shared", "demo.block"}
    with pytest.raises(InvalidPackage, match=r"demo\.hidden"):
        source_list(env.catalog, env.catalog.read_recipe(top), input_name="demo.hidden", dev=True)


def test_native_tool_is_not_an_artifact_input(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path)
    env.publish(env.package(Ref("demo.generator/1.0"), files={"generator": "script"}))
    path = _stage(env, "scripts", "    tool_requires = 'demo.generator/[>=1 <2]'\n")
    assert "demo.generator/1.0 [tool]" in _command(env.catalog, path, "tree")
    manifest = Path(_command(env.catalog, path, "install"))
    assert yaml.safe_load(manifest.read_text()) == {"inputs": {}}
    env.catalog.publish(env.catalog.read_recipe(path))


def test_lock_checks_versions_shared_by_runtime_and_dev(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    _rtl(env, "common")
    _rtl(env, "vip", "common")
    env.publish(env.package(Ref("demo.common/2.0"), files={"result": "other"}))
    top = write_rtl_recipe(
        tmp_path,
        Ref("demo.top/1.0"),
        "    requires = 'demo.common/2.0'\n    test_requires = 'demo.vip/1.0'\n",
    )
    client = env.catalog._client
    assert len(client.graph(top).nodes) == 2
    with pytest.raises(CatalogError, match=r"demo\.common"):
        env.catalog.lock(top)


@pytest.mark.parametrize("track", [True, False], ids=["git", "package"])
def test_script_package_is_discoverable_without_rtl_type(
    conan_server: LocalServer, tmp_path: Path, *, track: bool
) -> None:
    env = Sandbox(conan_server, tmp_path)
    scripts = write_rtl_recipe(
        env.root / "scripts",
        Ref("demo.scripts/1.0"),
        f"    pkg_types = ('scripts',)\n    track_sources = {track}\n"
        + ("" if track else "    outputs = {'setup': 'setup.tcl'}\n"),
    )
    env.catalog.lock(scripts)
    (scripts.parent / "setup.tcl").write_text("puts setup\n")
    (scripts.parent / "sources.yaml").write_text(
        "filesets: {scripts: {file_type: tclSource, files: [setup.tcl]}}\n"
        "targets: {export: [scripts]}\n"
    )
    if track:
        git_upstream(git_repository(scripts.parent), tmp_path / "origin.git")
    env.catalog.publish(env.catalog.read_recipe(scripts))
    project = _stage(env, "report", "    requires = 'demo.scripts/1.0'\n")
    (project.parent / "sources.yaml").write_text(
        "filesets: {design: [tb.sv]}\ntargets: {sim: {filesets: [design], tops: [tb]}}\n"
    )
    (project.parent / "tb.sv").write_text("module tb; endmodule\n")
    reader = env.new_catalog()
    with trace_operations() as trace:
        tree = json.loads(_command(reader, project, "tree", "--json"))["root"]
    assert tree["has_sources_yaml"] and tree["children"][0]["has_sources_yaml"]
    assert trace.package_downloads == trace.source_clones == 0
    data = yaml.safe_load(_command(reader, project, "rtl", "sources", "--format", "yaml"))
    setup, tb = data["files"]
    assert data["file_types"] == {setup: "tclSource", tb: "systemVerilogSource"}
    assert Path(setup).read_text() == "puts setup\n"
    assert _command(reader, project, "rtl", "sources", "--file-type", "tclSource") == setup
    assert _command(reader, project, "rtl", "sources", "--input", "demo.scripts") == setup
    assert _command(reader, project, "rtl", "targets", "--input", "demo.scripts") == "export"
    assert _command(reader, project, "slang") == "Slang check passed"
    folder = Path(_command(reader, project, "xcelium", "sim", "--setup-only"))
    assert f"-input\n{setup}" in (folder / "xrun.f").read_text()
