"""Ordering policies on the components of a single compilation unit."""

from pathlib import Path

import pytest

from tests.fixture_git import git_repository, git_upstream, write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage, SingleUnitCheckError
from vectra.api.records import Ref
from vectra.api.rtl import source_list
from vectra.api.single_unit import order_single_unit
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home

_FILES = "filesets: {rtl: {add: ['*.sv']}}\ntargets: {default: {filesets: [rtl]}}\n"
_LIB = '    requires_packages = ("ip.library/1.0",)\n'
_MACRO = "module leaf; logic [`LEAF_WIDTH-1:0] data; endmodule\n"
_DEF = "`define LEAF_WIDTH 4\n"
_TOP = "module top; leaf dut(); endmodule\n"


def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Catalog:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    library = tmp_path / "library"
    write_rtl_recipe(library, Ref("ip.library/1.0"))
    workspace.add(library)
    monkeypatch.chdir(workspace.path.parent)
    return catalog


@pytest.mark.parametrize("root_mode", ["none", "packages"])
def test_full_dependency_only_repairs_its_own_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_mode: str
) -> None:
    library = tmp_path / "library"
    write_files(
        library,
        {
            "sources.yaml": _FILES,
            "vectra.yaml": "single_unit: {ordering: full}\n",
            "leaf.sv": _MACRO,
            "width.sv": _DEF,
        },
    )
    catalog = _workspace(tmp_path, monkeypatch)
    root = tmp_path / "root"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(root, {"sources.yaml": _FILES, "top.sv": _TOP})
    recipe = locked_recipe(catalog, path)
    config = VectraConfig.model_validate({"single_unit": {"ordering": root_mode}})
    expected = (library / "width.sv", library / "leaf.sv", root / "top.sv")
    assert source_list(catalog, recipe, "top", config=config).files == expected
    raw = source_list(catalog, recipe, "top", single_unit=True)
    assert order_single_unit(raw, packages_only=True).files == expected
    (root / "top.sv").write_text("module top; leaf dut(); logic [`ROOT_WIDTH:0] a; endmodule\n")
    (root / "width.sv").write_text("`define ROOT_WIDTH 3\n")
    with pytest.raises(SingleUnitCheckError, match="ROOT_WIDTH") as caught:
        source_list(catalog, recipe, "top", config=config)
    assert caught.value.sources.files == (*expected, root / "width.sv")


@pytest.mark.parametrize("promote", [False, True], ids=("move-package", "promote-header"))
def test_repair_in_dependency_cannot_change_consumer_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, promote: bool
) -> None:
    provider = "width.svh" if promote else "width.sv"
    trace = "`define TRACE\n"
    library = tmp_path / "library"
    write_files(
        library,
        {
            "sources.yaml": _FILES,
            "vectra.yaml": "single_unit: {ordering: full}\n",
            "leaf.sv": _MACRO,
            provider: trace + _DEF if promote else _DEF,
        },
    )
    catalog = _workspace(tmp_path, monkeypatch)
    root = tmp_path / "root"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(
        root,
        {
            "sources.yaml": _FILES,
            "top.sv": "module top; import words::*; leaf dut();\n"
            "`ifdef TRACE\nlogic enabled;\n`endif\nendmodule\n",
            "words.sv": ("" if promote else trace) + "package words; endpackage\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    with pytest.raises(InvalidPackage, match=r"changes active syntax in .*top\.sv"):
        source_list(catalog, recipe, "top")

    # The same moves are safe without the change to TRACE.
    (library / provider).write_text(_DEF)
    (root / "words.sv").write_text("package words; endpackage\n")
    ordered = source_list(catalog, recipe, "top")
    assert [file.name for file in ordered.files] == [provider, "leaf.sv", "words.sv", "top.sv"]


@pytest.mark.parametrize("root_mode", ["packages", "full"])
@pytest.mark.parametrize("local_mode", ["{ordering: none}", "false"])
def test_dependency_can_keep_its_declared_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_mode: str, local_mode: str
) -> None:
    library = tmp_path / "library"
    write_files(
        library,
        {
            "sources.yaml": _FILES,
            "vectra.yaml": f"single_unit: {local_mode}\n",
            "leaf.sv": "module leaf; import words::*; word_t value; endmodule\n",
            "words.sv": "package words; typedef logic word_t; endpackage\n",
        },
    )
    catalog = _workspace(tmp_path, monkeypatch)
    root = tmp_path / "root"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(root, {"sources.yaml": _FILES, "top.sv": _TOP})
    recipe = locked_recipe(catalog, path)
    config = VectraConfig.model_validate({"single_unit": {"ordering": root_mode}})
    leaf, words, top = library / "leaf.sv", library / "words.sv", root / "top.sv"
    assert source_list(catalog, recipe, "top", config=config).files == (leaf, words, top)
    (library / "vectra.yaml").write_text("single_unit: {ordering: packages}\n")
    assert source_list(catalog, recipe, "top", config=config).files == (words, leaf, top)


def test_transitive_inheritance_uses_root_and_keeps_package_only_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    library = tmp_path / "library"
    write_rtl_recipe(library, Ref("ip.library/1.0"))
    write_files(
        library,
        {
            "sources.yaml": _FILES,
            "leaf.sv": _MACRO,
            "width.sv": _DEF,
            "vectra.yaml": "log_file: ignored.log\nreports: {compile_inputs: true}\n",
        },
    )
    middle = tmp_path / "middle"
    write_rtl_recipe(middle, Ref("ip.middle/1.0"), _LIB)
    write_files(
        middle,
        {
            "sources.yaml": _FILES,
            "vectra.yaml": "single_unit: {ordering: packages}\n",
            "middle.sv": "module middle; import words::*; leaf dut();\n"
            "`ifdef FEATURE\nlogic flag;\n`endif\nendmodule\n",
            "option.sv": "`define FEATURE\n",
            "words.sv": "package words; typedef logic word_t; endpackage\n",
            "include/unused.svh": "// should not add an include directory\n",
        },
    )
    workspace.add(library)
    workspace.add(middle)
    monkeypatch.chdir(workspace.path.parent)
    root = tmp_path / "root"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), '    requires_packages = ("ip.middle/1.0",)\n')
    write_files(root, {"sources.yaml": _FILES, "top.sv": "module top; middle u(); endmodule\n"})
    config = VectraConfig.model_validate({"single_unit": {"ordering": "full"}})
    result = source_list(catalog, locked_recipe(catalog, path), "top", config=config)
    assert result.files == (
        library / "width.sv",
        library / "leaf.sv",
        middle / "words.sv",
        middle / "middle.sv",
        middle / "option.sv",
        root / "top.sv",
    )
    assert not result.incdirs
    assert not Path("ignored.log").exists()
    assert not Path(".vectra/reports").exists()


def test_header_discovery_and_literal_order_are_component_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = tmp_path / "library"
    write_files(
        library,
        {
            "sources.yaml": _FILES.replace("['*.sv']", "[leaf.sv, width.sv, .]"),
            "leaf.sv": _MACRO,
            "width.sv": _DEF,
            "include/other.svh": "// unused\n",
        },
    )
    catalog = _workspace(tmp_path, monkeypatch)
    root = tmp_path / "root"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(root, {"sources.yaml": _FILES, "top.sv": _TOP})
    recipe = locked_recipe(catalog, path)
    config = VectraConfig.model_validate({"single_unit": {"ordering": "full"}})
    with pytest.raises(InvalidPackage, match="explicit order"):
        source_list(catalog, recipe, "top", config=config)
    (library / "vectra.yaml").write_text(
        "single_unit: {respect_explicit_order: false, discover_headers: false}\n"
    )
    result = source_list(catalog, recipe, "top", config=config)
    assert result.files == (library / "width.sv", library / "leaf.sv", root / "top.sv")
    assert not result.incdirs


@pytest.mark.conan_remote
@pytest.mark.parametrize("checkout", [True, False])
def test_published_dependency_keeps_its_ordering(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path, *, checkout: bool
) -> None:
    library = tmp_path / "library"
    fields = (
        ""
        if checkout
        else (
            "    track_sources = False\n"
            '    artifacts = {"rtl/leaf.sv":"rtl/leaf.sv","rtl/width.sv":"rtl/width.sv"}\n'
        )
    )
    path = write_rtl_recipe(library, Ref("ip.library/1.0"), fields)
    write_files(library, {"vectra.yaml": "single_unit: {ordering: full}\n"})
    write_files(
        library if checkout else library / "rtl",
        {"sources.yaml": _FILES, "leaf.sv": _MACRO, "width.sv": _DEF},
    )
    if checkout:
        git_repository(library)
        git_upstream(library, tmp_path / "library.git")
    locked_recipe(catalog, path, commit=checkout).publish(catalog)
    (library / "vectra.yaml").write_text("single_unit: false\n")
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    root = tmp_path / "root"
    consumer = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(root, {"sources.yaml": _FILES, "top.sv": _TOP})
    result = source_list(reader, locked_recipe(reader, consumer), "top")
    assert [item.name for item in result.files] == ["width.sv", "leaf.sv", "top.sv"]
