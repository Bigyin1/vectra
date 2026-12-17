"""Publish and register the same handwritten recipe through Conan."""

from pathlib import Path
from unittest.mock import patch

import pytest
import yaml  # type: ignore[import-untyped]

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_git import git_repository, git_upstream
from tests.fixture_publication import create_lockfile, publish
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Ref
from vectra.api.rtl import RtlMetadata, RtlPackage, source_list
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home

_RTL = """\
from vectra.api.recipes import RtlRecipe
from vectra.api.records import ComponentKind


class Design(RtlRecipe):
    name = "demo.design"
    version = "1.2"
    component_kind = ComponentKind.HARD_MACRO
"""


@pytest.mark.parametrize(
    ("name", "fields"),
    [
        ("demo.soc", '    requires_packages = ("demo.cpu.be.result/1.0",)'),
        ("demo.soc.be.netlist", '    requires_packages = ("other.soc.be.result/1.0",)'),
        ("demo.soc.be.netlist", '    upstream = {"rtl": "demo.cpu.dft.rtl/1.0"}'),
        ("demo.sram.mem.result", "    primary = True"),
    ],
)
def test_recipe_rejects_stage_coordinates_for_primary_inputs(
    catalog: Catalog, tmp_path: Path, name: str, fields: str
) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text(
        "from vectra.api.recipes import PackageRecipe\n\n"
        "class Recipe(PackageRecipe):\n"
        f"    name = {name!r}\n"
        "    version = '1.0'\n"
        f"{fields}\n"
    )
    with pytest.raises(CatalogError, match="two-part primary name"):
        catalog.read_recipe(path)


@pytest.mark.conan_remote
def test_authored_rtl_recipe_is_exported_verbatim_and_reused_as_editable(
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
        record = recipe.publish(catalog)
    assert [
        call.args[4] for call in commands.call_args_list if call.args[:2] == ("graph", "info")
    ] == [str(project / "conanfile.py")]
    assert [call.args[1] for call in commands.call_args_list if call.args[0] == "export-pkg"] == [
        str(project / "conanfile.py")
    ]
    assert record.has_source and record.ref.revision is not None
    exported = catalog._package(record.ref).recipe().directory
    assert (exported / "conanfile.py").read_text() == _RTL
    assert set(yaml.safe_load((exported / "conandata.yml").read_text())) == {
        "scm",
        "requires",
        "vectra",
    }
    assert RtlPackage(catalog.info(record.ref)).metadata == RtlMetadata(top="design_top")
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
        "    stage = 'synth'\n"
        "    artifacts = {'generated/netlist.v': 'build/netlist.v'}\n"
        "    payload = {'tool': 'example'}\n"
    )
    output = tmp_path / "build" / "netlist.v"
    output.parent.mkdir()
    output.write_text("module design; endmodule\n")

    published = locked_recipe(catalog, path).publish(catalog)
    assert published.payload == {"stage": "synth", "tool": "example"}
    assert not published.has_source
    packaged = catalog.get(published.ref)
    assert packaged.files["generated/netlist.v"].read_bytes() == output.read_bytes()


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
    requires_packages = ("demo.support/1.0",)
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
        patch(
            "vectra._internal.conan.lockfile.save_lockfile",
            side_effect=AssertionError("Lock write"),
        ),
        patch.object(
            catalog._client, "export_package", wraps=catalog._client.export_package
        ) as export,
    ):
        installed = recipe.dependency_packages(catalog)[dependency]
        recipe.publish(catalog)
    assert installed.ref == first.ref
    assert installed.files[artifact.name].read_text() == "original"
    assert export.call_args.kwargs["lockfile"] == recipe.lockfile
    assert recipe.lockfile.read_bytes() == lock

    create_lockfile(catalog, recipe.lockfile.parent)
    assert recipe.dependency_packages(catalog)[dependency].ref == second.ref


@pytest.mark.conan_remote
def test_stage_inputs_fetch_only_direct_artifacts_from_a_cold_cache(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "stage-inputs")
    library = env.publish(env.package(Ref("demo.techlib/1.0"), files={"cells.gds": "layout"}))
    netlist = env.publish(
        env.package(Ref("demo.soc.be.netlist/1.0"), files={"soc.v": "netlist"}),
        dependencies=(library.ref,),
    )
    scripts = env.publish(env.package(Ref("demo.scripts/1.0"), files={"scan.tcl": "script"}))
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe

class Scan(PackageRecipe):
    name = "demo.soc.dft.scan"
    upstream = {"synth": "demo.soc.be.netlist/1.0"}
    requires_packages = ("demo.scripts/1.0",)
""")
    create_lockfile(env.catalog, path.parent)
    reader = env.new_catalog()
    recipe = reader.read_recipe(path)
    with trace_operations() as trace:
        inputs = recipe.dependency_packages(reader)

    assert inputs[netlist.ref.without_revision()].files["soc.v"].read_text() == "netlist"
    assert inputs[scripts.ref.without_revision()].files["scan.tcl"].read_text() == "script"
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
