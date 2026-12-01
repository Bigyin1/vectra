"""Publish and register the same handwritten recipe through Conan."""

from pathlib import Path
from unittest.mock import patch

import pytest

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Ref
from vectra.api.rtl import RtlPackage, source_list
from vectra.api.workspace import Workspace
from vectra.testing import git_repository, git_upstream
from vectra.testing.configuration import configured_home

_RTL = """\
from vectra.api.recipes import RtlRecipe
from vectra.api.rtl import RtlKind, RtlMetadata


class Design(RtlRecipe):
    name = "demo.design"
    version = "1.2"
    rtl = RtlMetadata(RtlKind.HARD_MACRO, top="design", targets=("SYN",))
"""


@pytest.mark.conan_remote
def test_authored_rtl_recipe_is_exported_verbatim_and_reused_as_editable(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = git_repository(
        tmp_path / "design",
        {
            "conanfile.py": _RTL,
            "modules.yml": "modules: {design: {rtl_src: [design.sv]}}\n",
            "design.sv": "module design; endmodule\n",
        },
    )
    git_upstream(project, tmp_path / "upstream.git")
    recipe = catalog.read_recipe(project / "conanfile.py")
    assert isinstance(recipe, RtlRecipe)
    with patch.object(catalog._client, "run", wraps=catalog._client.run) as commands:
        assert source_list(catalog, recipe).files == (project / "design.sv",)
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
    assert RtlPackage(catalog.info(record.ref)).metadata == recipe.rtl
    assert not (project / "record.json").exists()
    assert not (project / "conandata.yml").exists()

    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    checkout = workspace.open(record.ref)
    assert (checkout / "conanfile.py").read_text() == _RTL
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

    published = catalog.read_recipe(path).publish(catalog)
    assert published.payload == {"stage": "synth", "tool": "example"}
    assert not published.has_source
    packaged = catalog.get(published.ref)
    assert packaged.files["generated/netlist.v"].read_bytes() == output.read_bytes()
