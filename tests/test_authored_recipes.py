"""Resolve working recipes and publish portable Conan packages."""

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml  # type: ignore[import-untyped]
from vectra_rtl import RtlMetadata, RtlSources, source_list
from vectra_rtl.recipes import RtlRecipe

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_git import git_repository, git_upstream
from tests.fixture_publication import create_lockfile, publish
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.records import Ref
from vectra.api.runtime import Result
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home

_RTL = """\
from vectra_rtl.recipes import RtlRecipe


class Design(RtlRecipe):
    name = "demo.design"
    version = "1.2"
    fixed_top = True
"""


@pytest.mark.conan_remote
def test_portable_release_keeps_original_recipe_for_editables(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = git_repository(
        tmp_path / "design",
        {
            "conanfile.py": _RTL,
            "sources.yaml": """\
filesets: {rtl: {add: [design.sv]}}
targets:
  synth:
    filesets: [rtl]
    tops: [design_top]
""",
            "design.sv": "module design_top; endmodule\n",
        },
    )
    git_upstream(project, tmp_path / "upstream.git")
    recipe = locked_recipe(catalog, project / "conanfile.py", commit=True)
    assert isinstance(recipe, RtlRecipe)
    with patch.object(catalog._client, "run", wraps=catalog._client.run) as commands:
        assert source_list(catalog, recipe, target="synth").files == (project / "design.sv",)
        record = catalog.prepare(recipe).publish()
    assert [
        call.args[4] for call in commands.call_args_list if call.args[:2] == ("graph", "info")
    ] == [str(project / "conanfile.py")]
    (staged,) = [Path(c.args[1]) for c in commands.call_args_list if c.args[0] == "export-pkg"]
    assert not staged.exists() and staged != project / "conanfile.py"
    assert (project / "conanfile.py").read_text() == _RTL
    assert record.has_source and record.ref.revision is not None
    exported = catalog._stored_recipe(record.ref).directory
    portable = (exported / "conanfile.py").read_text()
    assert "vectra_rtl" not in portable and str(project) not in portable
    assert "class BinaryRecipe(ConanFile)" in portable
    assert set(yaml.safe_load((exported / "conandata.yml").read_text())) == {
        "scm",
        "requires",
        "vectra",
    }
    assert RtlSources(catalog.info(record.ref)).metadata == RtlMetadata(top="design_top")
    assert not (project / "record.json").exists()
    assert not (project / "conandata.yml").exists()

    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    checkout = workspace.open(record.ref)
    assert (checkout / "conanfile.py").read_text() == _RTL
    assert (checkout / "conan.lock").read_bytes() == recipe.lockfile.read_bytes()
    assert workspace.members == {Ref("demo.design/1.2"): checkout}
    monkeypatch.chdir(workspace.path.parent)
    editable = catalog.get(record.ref.without_revision())
    assert editable.is_editable and editable.source == checkout


def test_read_recipe_requires_a_vectra_base(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = tmp_path / "conanfile.py"
    path.write_text("from conan import ConanFile\nclass Foreign(ConanFile):\n    pass\n")
    with pytest.raises(InvalidPackage, match="must inherit from PackageRecipe"):
        catalog.read_recipe(path)


@pytest.mark.conan_remote
def test_authored_package_can_declare_local_artifacts(catalog: Catalog, tmp_path: Path) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text(
        "from vectra.api.recipes import PackageRecipe\n"
        "class Netlist(PackageRecipe):\n"
        "    name = 'demo.design.be.netlist'\n"
        "    version = '1.2'\n"
        "    artifacts = {'generated/netlist.v': 'build/netlist.v'}\n"
        "    payload = {'tool': 'example'}\n"
    )
    output = tmp_path / "build" / "netlist.v"
    output.parent.mkdir()
    output.write_text("module design; endmodule\n")

    published = catalog.prepare(locked_recipe(catalog, path)).publish()
    assert published.payload == {"tool": "example"}
    assert not published.has_source
    packaged = catalog.get(published.ref)
    assert packaged.files["generated/netlist.v"].read_bytes() == output.read_bytes()


@pytest.mark.conan_remote
def test_resource_can_publish_a_prepared_file_set(catalog: Catalog, tmp_path: Path) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe
class Resources(PackageRecipe):
    name = "vectors"
    version = "1.0"
    artifacts = {"unused": "missing"}
    payload = {"seed": 1}
""")
    execution = catalog.prepare(locked_recipe(catalog, path))
    vector = tmp_path / "smoke.hex"
    vector.write_text("ff")
    shared = tmp_path / "nfs" / "large.hex"
    result = Result(
        {"smoke.hex": vector, "large.hex": shared},
        {"seed": 42},
        external_outputs=frozenset({"large.hex"}),
    )
    package = catalog.get(execution.publish(result).ref)
    assert package.payload == {"seed": 42}
    assert package.files.keys() == {"smoke.hex", "large.hex"}
    assert package.files["smoke.hex"].read_text() == "ff"
    assert package.files["large.hex"] == shared


def test_authored_recipe_requires_an_explicit_lockfile(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = catalog.read_recipe(write_rtl_recipe(tmp_path, Ref("demo.design/1.2")))
    with pytest.raises(InvalidPackage, match="Lockfile doesn't exist"):
        source_list(catalog, recipe, target="synth")
    assert not recipe.lockfile.exists()


@pytest.mark.conan_remote
def test_authored_recipe_reuses_lockfile_for_direct_inputs_and_publication(
    catalog: Catalog, tmp_path: Path
) -> None:
    dependency = Ref("demo.support/1.0")
    artifact = tmp_path / "script.tcl"
    artifact.write_text("original")
    first = publish(
        catalog, FIXTURE_RECIPE, PackageInput(dependency, files={artifact.name: artifact})
    )
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe

class Design(PackageRecipe):
    name = "demo.design"
    version = "1.2"
    requires = ("demo.support/1.0",)
""")
    recipe = locked_recipe(catalog, path)
    lock = recipe.lockfile.read_bytes()
    artifact.write_text("update")
    second = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(dependency, {"generation": 2}, files={artifact.name: artifact}),
        seed=True,
    )
    assert second.ref != first.ref

    with (
        trace_operations() as trace,
        patch(
            "vectra._internal.conan.lockfile.save_lockfile",
            side_effect=AssertionError("Lock write"),
        ),
        patch.object(
            catalog._client, "export_package", wraps=catalog._client.export_package
        ) as export,
    ):
        execution = catalog.prepare(recipe)
        installed = execution.context.dependencies[dependency.package_name]
        release = execution.publish()
    assert sum(cmd[:2] == ("graph", "info") for cmd in trace.commands) == 1
    assert catalog.context(release.ref).dependencies["demo.support"].ref == first.ref
    assert installed.ref == first.ref
    assert installed.files[artifact.name].read_text() == "original"
    assert export.call_args.kwargs["lockfile"] == recipe.lockfile
    assert recipe.lockfile.read_bytes() == lock

    create_lockfile(catalog, recipe.lockfile.parent)
    assert catalog.prepare(recipe).context.dependencies[dependency.package_name].ref == second.ref


@pytest.mark.conan_remote
def test_stage_inputs_fetch_only_direct_artifacts_from_a_cold_cache(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "stage-inputs")
    library = env.publish(env.package(Ref("demo.techlib/1.0"), files={"cells.gds": "layout"}))
    design = env.package(Ref("demo.soc.be.netlist/1.0"), files={"soc.v": "netlist"})

    netlist = env.publish(design, dependencies=(library.ref,))
    scripts = env.publish(env.package(Ref("demo.scripts/1.0"), files={"scan.tcl": "script"}))
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe

class Scan(PackageRecipe):
    name = "demo-scan"
    version = "1.0"
    requires = ("demo.soc.be.netlist/1.0", "demo.scripts/1.0")
""")
    create_lockfile(env.catalog, path.parent)
    reader = env.new_catalog()
    recipe = reader.read_recipe(path)
    with trace_operations() as trace:
        inputs = dict(reader.prepare(recipe).context.dependencies)
        assert trace.package_downloads == 0
        assert inputs[netlist.ref.package_name].files["soc.v"].read_text() == "netlist"
        assert inputs[scripts.ref.package_name].files["scan.tcl"].read_text() == "script"
    assert sum(cmd[:2] == ("graph", "info") for cmd in trace.commands) == 1
    assert trace.package_downloads == 2
    assert trace.installs == 0


@pytest.mark.conan_remote
def test_get_files_uses_only_the_requested_package_metadata(
    catalog: Catalog, tmp_path: Path
) -> None:
    leaf = publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("demo.leaf/1.0")))
    output = tmp_path / "report.txt"
    output.write_text("result")
    root = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref("demo.root/1.0"), files={output.name: output}),
        dependencies=(leaf.ref,),
    )
    leaf_metadata = catalog._client.cache_path(str(leaf.ref)) / "conandata.yml"
    data = yaml.safe_load(leaf_metadata.read_text())
    data["vectra"] = []
    leaf_metadata.write_text(yaml.safe_dump(data))

    assert catalog.get(root.ref).files[output.name].read_text() == "result"
    with pytest.raises(InvalidPackage, match="metadata must be a mapping"):
        catalog.info(leaf.ref)


@pytest.mark.conan_remote
def test_resource_context_rejects_relocked_dependencies(catalog: Catalog, tmp_path: Path) -> None:
    tools = Ref("tools/1.0")
    first = publish(catalog, FIXTURE_RECIPE, PackageInput(tools, {"generation": 1}))
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe

class Report(PackageRecipe):
    name = "report"
    version = "1.0"
    requires = "tools/1.0"
""")
    recipe = locked_recipe(catalog, path)
    execution = catalog.prepare(recipe)
    assert execution.context.dependencies["tools"].ref == first.ref
    second = publish(catalog, FIXTURE_RECIPE, PackageInput(tools, {"generation": 2}, tags=("v2",)))
    create_lockfile(catalog, tmp_path)
    with pytest.raises(Conflict, match=r"conan\.lock changed"):
        execution.publish()
    release = catalog.prepare(recipe).publish()
    assert catalog.context(release.ref).dependencies["tools"].ref == second.ref


def _native(home: Path, folder: Path, *args: str, standalone: bool = False) -> str:
    """Run the actual Conan CLI without Vectra's in-process session."""
    script = """import sys
from conans.conan import run
if sys.argv.pop(1) == 'standalone':
    sys.modules.update(dict.fromkeys(('vectra', 'vectra_rtl', 'publisher_flow')))
else:
    sys.path.insert(0, sys.argv[1])
sys.argv.pop(1)
sys.exit(run())
"""
    result = subprocess.run(  # noqa: S603 - fixed CLI entry point and local test projects
        [
            sys.executable,
            "-I",
            "-c",
            script,
            "standalone" if standalone else "local",
            str(folder),
            *args,
        ],
        cwd=folder,
        env={**os.environ, "CONAN_HOME": str(home)},
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


@pytest.mark.conan_remote
def test_native_working_commands_and_standalone_consumer(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib = publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("support/1.0")))
    netlist = publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("netlist/1.0")))
    project = tmp_path / "producer"
    project.mkdir()
    (
        project / "publisher_flow.py"
    ).write_text("""from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Artifact, Interface, Package

class Layout(Interface):
    id = "demo.physical"
    version = "1.0"
    lef = Artifact()

class Producer(PackageRecipe):
    result = Layout
    options = {"tracks": ["7", "9"]}
    default_options = {"tracks": "9"}

    @classmethod
    def resolve_inputs(cls):
        yield Input("support/1.0", Package, "runtime", pin=True)
        yield Input("netlist/1.0", Package, "build")
""")
    declaration = """from publisher_flow import Producer
class Cpu(Producer):
    name = "cpu-layout"
    version = "1.0"
    artifacts = {"lef": "cpu.lef"}
"""
    path = project / "conanfile.py"
    path.write_text(declaration)
    (project / "cpu.lef").write_text("macro")
    home = catalog._client.home
    assert "cpu-layout" in _native(home, project, "inspect", ".")
    assert str(lib.ref) in _native(home, project, "graph", "info", ".", "--no-remote")
    _native(home, project, "lock", "create", ".", "--no-remote")
    _native(home, project, "install", ".", "--no-remote", "--envs-generation=false")
    assert str(lib.ref) in (project / "conan.lock").read_text()
    with monkeypatch.context() as local:
        local.syspath_prepend(str(project))
        published = catalog.prepare(catalog.read_recipe(path)).publish()
    assert path.read_text() == declaration
    stored = catalog._stored_recipe(published.ref)
    assert "publisher_flow" not in (stored.directory / "conanfile.py").read_text()
    assert "pins" not in stored.data and "build_inputs" not in stored.data
    history = catalog.resolve(published.ref)._history(published.ref).export()
    assert history["pins"] == [{"ref": str(lib.ref), "package_id": lib.package_id}]
    assert history["build_inputs"] == [
        {"ref": str(netlist.ref), "package_id": netlist.package_id, "direct": True}
    ]

    _check_standalone_install(
        conan_server.configure(tmp_path / "cold"), tmp_path, published.ref, lib.ref
    )


def _check_standalone_install(cache: Path, tmp_path: Path, published: Ref, runtime: Ref) -> None:
    args = ("--requires", str(published))
    output = tmp_path / "consumer.json"
    _native(
        cache,
        tmp_path,
        "graph",
        "info",
        *args,
        "--format=json",
        f"--out-file={output}",
        standalone=True,
    )
    nodes = json.loads(output.read_text())["graph"]["nodes"].values()
    refs = {node["ref"] for node in nodes if node["name"]}
    assert {str(runtime), str(published)} <= refs
    assert any(ref.startswith("netlist/1.0#") for ref in refs)
    _native(cache, tmp_path, "install", *args, "--build=never", standalone=True)
    assert Catalog(cache).get(published).files["lef"].read_text() == "macro"


@pytest.mark.conan_remote
def test_custom_package_id_cannot_be_silently_discarded(catalog: Catalog, tmp_path: Path) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe
class Custom(PackageRecipe):
    name = "custom"
    version = "1.0"
    def package_id(self):
        self.info.clear()
""")
    with pytest.raises(InvalidPackage, match="custom package_id"):
        catalog.prepare(locked_recipe(catalog, path)).publish()
