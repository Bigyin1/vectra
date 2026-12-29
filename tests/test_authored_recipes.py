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
from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.install import install
from vectra._internal.packages.records import Ref
from vectra._internal.publication import PackageInput
from vectra._internal.rtl.inputs import source_list
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home

_RTL = """\
from vectra.api.recipes import PackageRecipe


class Design(PackageRecipe):
    name = "demo.design"
    version = "1.2"
    track_sources = True
    pkg_types = ('rtl', 'hard-macro')
"""


@pytest.mark.conan_remote
def test_authored_rtl_recipe_is_exported_verbatim_and_reused_as_editable(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = git_repository(
        tmp_path / "design",
        {
            "conanfile.py": _RTL,
            "sources.yaml": """\
filesets: {rtl: [design.sv]}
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
    assert "rtl" in recipe.pkg_types
    with patch.object(catalog._client, "run", wraps=catalog._client.run) as commands:
        assert source_list(catalog, recipe, target="synth").files == (project / "design.sv",)
        record = catalog.publish(recipe)
    assert [
        call.args[4] for call in commands.call_args_list if call.args[:2] == ("graph", "info")
    ] == [str(project / "conanfile.py")]
    assert [call.args[1] for call in commands.call_args_list if call.args[0] == "install"] == [
        str(project / "conanfile.py")
    ]
    assert [call.args[1] for call in commands.call_args_list if call.args[0] == "export-pkg"] == [
        str(project / "conanfile.py")
    ]
    assert record.has_source and record.ref.revision is not None
    exported = catalog.published_recipe(record.ref).directory
    assert (exported / "conanfile.py").read_text() == _RTL
    assert set(yaml.safe_load((exported / "conandata.yml").read_text())) == {
        "scm",
        "requires",
        "vectra",
    }
    assert catalog.published_recipe(record.ref).record.pkg_types == ("rtl", "hard-macro")
    assert not (project / "record.json").exists()
    assert not (project / "conandata.yml").exists()

    workspace = catalog.workspace(tmp_path / "workspace/conanws.yml")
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
        "    pkg_types = ('netlist',)\n"
        "    name = 'demo.design.be.netlist'\n"
        "    version = '1.2'\n"
        "    outputs = {'netlist': {'path': 'build/netlist.v', "
        "'destination': 'generated/netlist.v'}}\n"
        "    payload = {'tool': 'example'}\n"
    )
    output = tmp_path / "build" / "netlist.v"
    output.parent.mkdir()
    output.write_text("module design; endmodule\n")

    published = catalog.publish(locked_recipe(catalog, path))
    assert published.payload == {"tool": "example"}
    assert not published.has_source
    packaged = catalog.get(published.ref)
    assert packaged.files["generated/netlist.v"].read_bytes() == output.read_bytes()


@pytest.mark.parametrize("field", ["artifacts", "output_schema"])
def test_replaced_output_fields_cannot_publish_empty_packages(tmp_path: Path, field: str) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(tmp_path, Ref("demo.cpu/1.0"), f"    {field} = 'out.yaml'\n")
    with pytest.raises(InvalidPackage, match=r"replace .* with outputs"):
        catalog.publish(catalog.read_recipe(path))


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
        catalog,
        FIXTURE_RECIPE,
        PackageInput(dependency, files={artifact.name: artifact}, pkg_types=("fixture",)),
    )
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe

class Design(PackageRecipe):
    pkg_types = ("fixture",)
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
        PackageInput(
            dependency, {"generation": 2}, files={artifact.name: artifact}, pkg_types=("fixture",)
        ),
        seed=True,
    )
    assert second.ref != first.ref

    with patch.object(
        catalog._client, "export_package", wraps=catalog._client.export_package
    ) as export:
        installed = install(catalog, recipe)
        assert installed is not None
        entry = yaml.safe_load(installed.read_text())["inputs"]["fixture"][0]
        catalog.publish(recipe)
    assert entry["ref"] == str(first.ref)
    assert Path(entry["artifacts"][artifact.name][0]).read_text() == "original"
    assert export.call_args.kwargs["lockfile"] == recipe.lockfile
    assert recipe.lockfile.read_bytes() == lock

    create_lockfile(catalog, recipe.lockfile.parent)
    install(catalog, recipe)
    assert yaml.safe_load(installed.read_text())["inputs"]["fixture"][0]["ref"] == str(second.ref)


@pytest.mark.conan_remote
def test_install_groups_transitive_inputs_by_type_in_dependency_order(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "stage-inputs")
    library = env.publish(
        env.package(Ref("zlib/1.0"), pkg_types=("physical", "cells"), files={"cells.gds": "layout"})
    )
    netlist = env.publish(
        env.package(
            Ref("cpu-netlist/1.0"), pkg_types=("physical", "dft.rtl"), files={"soc.v": "netlist"}
        ),
        dependencies=(library.ref,),
    )
    scripts = env.publish(
        env.package(Ref("demo.scripts/1.0"), pkg_types=("scripts",), files={"scan.tcl": "script"}),
        dependencies=(library.ref,),
    )
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe

class Scan(PackageRecipe):
    pkg_types = ("scan",)
    name = "demo.soc.dft.scan"
    version = "2.0"
    requires = ("cpu-netlist/1.0", "demo.scripts/1.0")
""")
    create_lockfile(env.catalog, path.parent)
    reader = env.new_catalog()
    with trace_operations() as trace:
        manifest = install(reader, reader.read_recipe(path))
    assert manifest is not None
    groups = yaml.safe_load(manifest.read_text())["inputs"]
    assert set(groups) == {"physical", "cells", "dft.rtl", "scripts"}
    first, second = groups["physical"]
    assert first["ref"] == str(library.ref) and not first["direct"]
    assert second["ref"] == str(netlist.ref) and second["direct"]
    assert groups["cells"] == [first]
    assert groups["dft.rtl"] == [second]
    assert [item["ref"] for item in groups["scripts"]] == [str(scripts.ref)]
    assert [cmd[0] for cmd in trace.commands] == ["install"]
    assert trace.package_downloads == 3
    assert trace.recipe_reads == 3


@pytest.mark.conan_remote
def test_get_files_uses_only_the_requested_package_metadata(
    catalog: Catalog, tmp_path: Path
) -> None:
    leaf = publish(
        catalog, FIXTURE_RECIPE, PackageInput(Ref("demo.leaf/1.0"), pkg_types=("fixture",))
    )
    output = tmp_path / "report.txt"
    output.write_text("result")
    root = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref("demo.root/1.0"), files={output.name: output}, pkg_types=("fixture",)),
        dependencies=(leaf.ref,),
    )
    leaf_metadata = catalog._client.cache_path(str(leaf.ref)) / "conandata.yml"
    data = yaml.safe_load(leaf_metadata.read_text())
    data["vectra"] = []
    leaf_metadata.write_text(yaml.safe_dump(data))

    assert catalog.get(root.ref).files[output.name].read_text() == "result"
    with pytest.raises(InvalidPackage, match="metadata must be a mapping"):
        catalog.published_recipe(leaf.ref)


@pytest.mark.parametrize(
    ("declaration", "message"),
    [
        ("", "at least one"),
        ("pkg_types = ()", "at least one"),
        ("pkg_types = 'pnr'", "list or tuple"),
        ("pkg_types = ['pnr', ' ']", "nonempty"),
        ("pkg_types = ['pnr', 'pnr']", "Duplicate"),
        ("types = ['rtl']", "pkg_types"),
    ],
)
def test_package_must_declare_types(tmp_path: Path, declaration: str, message: str) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text(
        "from vectra.api import PackageRecipe\nclass Backend(PackageRecipe):\n"
        "    name = 'implementation'\n    version = '1.0'\n"
        f"    {declaration}\n"
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    with pytest.raises(InvalidPackage, match=message):
        catalog.read_recipe(path)


@pytest.mark.parametrize("kind", ["rtl", "scripts"])
def test_source_tracking_is_an_explicit_publication_choice(tmp_path: Path, kind: str) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text(
        "from vectra.api import PackageRecipe\nclass Recipe(PackageRecipe):\n"
        f"    name = 'cpu'\n    version = '1.0'\n    pkg_types = ('{kind}',)\n"
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = catalog.read_recipe(path)
    assert recipe._publication_input().source is None
    (tmp_path / "sources.yaml").write_text("targets: {export: {}}\n")
    with pytest.raises(InvalidPackage, match="track_sources"):
        recipe._publication_input()
