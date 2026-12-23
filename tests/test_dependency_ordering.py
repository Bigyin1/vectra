"""Ordering policies on the components of a single compilation unit."""

from pathlib import Path
from unittest.mock import patch

import pytest
import typer
from typer.testing import CliRunner

from tests.fixture_git import git_repository, git_upstream, write_files
from tests.helpers import MANUAL_ORDER, locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from vectra._internal.config import VectraConfig
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
from vectra._internal.packages.workspace import Workspace
from vectra._internal.rtl.inputs import sort_packages, source_list
from vectra._internal.rtl.slang import run_slang
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home
from vectra.tools.cli import ConfigOption, add_slang_command

_FILES = "filesets: {rtl: {add: ['*.sv']}}\ntargets: {default: {filesets: [rtl]}}\n"
_LIB = '    requires = ("ip.library/1.0",)\n'
_LEAF = "module leaf; import widths::*; width_t data; endmodule\n"
_WIDTHS = "package widths; typedef logic [3:0] width_t; endpackage\n"
_TOP = "module top; leaf dut(); endmodule\n"


def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Catalog:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    library = tmp_path / "library"
    write_rtl_recipe(library, Ref("ip.library/1.0"))
    workspace.add(library)
    monkeypatch.chdir(workspace.path.parent)
    return catalog


@pytest.mark.parametrize("enabled", [False, True])
def test_root_controls_package_order_for_all_components(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    library = tmp_path / "library"
    write_files(
        library,
        {
            "sources.yaml": _FILES,
            "vectra.yaml": "sort_packages: true\n",
            "leaf.sv": _LEAF,
            "width.sv": _WIDTHS,
        },
    )
    catalog = _workspace(tmp_path, monkeypatch)
    root = tmp_path / "root"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(root, {"sources.yaml": _FILES, "top.sv": _TOP})
    recipe = locked_recipe(catalog, path)
    config = VectraConfig(sort_packages=enabled)
    sorted_files = (library / "width.sv", library / "leaf.sv", root / "top.sv")
    expected = (
        sorted_files if enabled else (library / "leaf.sv", library / "width.sv", root / "top.sv")
    )
    assert source_list(catalog, recipe, "top", config=config).files == expected
    raw = source_list(catalog, recipe, "top", config=MANUAL_ORDER)
    assert sort_packages(raw).files == sorted_files
    (root / "top.sv").write_text("module top; leaf dut(); logic [`ROOT_WIDTH:0] a; endmodule\n")
    (root / "width.sv").write_text("`define ROOT_WIDTH 3\n")
    resolved = source_list(catalog, recipe, "top", config=config)
    assert resolved.files == (*expected, root / "width.sv")
    assert not run_slang(resolved)


@pytest.mark.parametrize("local_mode", ["false", "not-a-valid-config"])
def test_root_packages_ignores_dependency_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, local_mode: str
) -> None:
    library = tmp_path / "library"
    write_files(
        library,
        {
            "sources.yaml": _FILES,
            "vectra.yaml": f"sort_packages: {local_mode}\n",
            "leaf.sv": "module leaf; import words::*; word_t value; endmodule\n",
            "words.sv": "package words; typedef logic word_t; endpackage\n",
        },
    )
    catalog = _workspace(tmp_path, monkeypatch)
    root = tmp_path / "root"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(root, {"sources.yaml": _FILES, "top.sv": _TOP})
    recipe = locked_recipe(catalog, path)
    config = VectraConfig()
    leaf, words, top = library / "leaf.sv", library / "words.sv", root / "top.sv"
    assert source_list(catalog, recipe, "top", config=config).files == (words, leaf, top)


def test_manual_root_preserves_every_transitive_group(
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
            "leaf.sv": _LEAF,
            "width.sv": _WIDTHS,
            "vectra.yaml": "log_file: ignored.log\n",
        },
    )
    middle = tmp_path / "middle"
    write_rtl_recipe(middle, Ref("ip.middle/1.0"), _LIB)
    write_files(
        middle,
        {
            "sources.yaml": _FILES,
            "vectra.yaml": "sort_packages: true\n",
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
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), '    requires = ("ip.middle/1.0",)\n')
    write_files(root, {"sources.yaml": _FILES, "top.sv": "module top; middle u(); endmodule\n"})
    config = VectraConfig(sort_packages=False)
    result = source_list(catalog, locked_recipe(catalog, path), "top", config=config)
    assert result.files == (
        library / "leaf.sv",
        library / "width.sv",
        middle / "middle.sv",
        middle / "option.sv",
        middle / "words.sv",
        root / "top.sv",
    )
    assert not result.incdirs
    assert not Path("ignored.log").exists()
    assert not Path(".vectra/reports").exists()


@pytest.mark.conan_remote
@pytest.mark.parametrize("checkout", [True, False])
def test_root_controls_published_dependency_ordering(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path, *, checkout: bool
) -> None:
    library = tmp_path / "library"
    fields = (
        ""
        if checkout
        else (
            "    track_sources = False\n"
            '    artifacts = {"rtl/leaf.sv":"rtl/leaf.sv","rtl/width.sv":"rtl/width.sv",'
            '"rtl/inc/dep.vh":"rtl/inc/dep.vh"}\n'
        )
    )
    path = write_rtl_recipe(library, Ref("ip.library/1.0"), fields)
    write_files(library, {"vectra.yaml": "sort_packages: true\nauto_incdirs: true\n"})
    write_files(
        library if checkout else library / "rtl",
        {"sources.yaml": _FILES, "leaf.sv": _LEAF, "width.sv": _WIDTHS, "inc/dep.vh": ""},
    )
    if checkout:
        git_repository(library)
        git_upstream(library, tmp_path / "library.git")
    catalog.publish(locked_recipe(catalog, path, commit=checkout))
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    root = tmp_path / "root"
    consumer = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(root, {"sources.yaml": _FILES, "top.sv": _TOP})
    config = VectraConfig(sort_packages=False)
    result = source_list(reader, locked_recipe(reader, consumer), "top", config=config)
    assert result.incdirs == (result.files[0].parent / "inc",)
    assert [item.name for item in result.files] == ["leaf.sv", "width.sv", "top.sv"]
    assert [item.name for item in sort_packages(result).files] == ["width.sv", "leaf.sv", "top.sv"]


def _cli(catalog: Catalog) -> typer.Typer:
    app = typer.Typer()

    @app.callback()
    def configure(config: ConfigOption = None) -> None:
        pass

    add_slang_command(app, catalog_factory=lambda _: catalog)
    return app


@pytest.mark.parametrize("enabled", [True, False])
def test_check_uses_the_generated_dependency_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    write_files(
        tmp_path / "library",
        {
            "sources.yaml": _FILES,
            "vectra.yaml": "sort_packages: true\n",
            "leaf.sv": _LEAF,
            "width.sv": _WIDTHS,
        },
    )
    catalog = _workspace(tmp_path, monkeypatch)
    root = tmp_path / "root"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(root, {"sources.yaml": _FILES, "top.sv": _TOP})
    cfg = tmp_path / "vectra.yaml"
    cfg.write_text(f"sort_packages: {enabled}\n")
    inputs = source_list(
        catalog, locked_recipe(catalog, path), "top", config=VectraConfig.load(cfg)
    )
    with patch("vectra._internal.rtl.slang.run_slang", wraps=run_slang) as driver:
        result = CliRunner().invoke(
            _cli(catalog), ["--config", str(cfg), "slang", "top", "--recipe", str(path)]
        )
    driver.assert_called_once_with(inputs, args=())
    assert result.exit_code == int(not run_slang(inputs))


def test_check_prints_local_and_inherited_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    library = tmp_path / "library"
    write_files(
        library,
        {
            "sources.yaml": "filesets: {rtl: {add: [leaf.sv], incdirs: [.]}}\n"
            "targets: {default: {filesets: [rtl]}}\n",
            "leaf.sv": 'module leaf;\n`include "parts.svh"\nendmodule\n',
            "parts.svh": "absent a();\nabsent b();\n",
        },
    )
    catalog = _workspace(tmp_path, monkeypatch)
    path = write_rtl_recipe(tmp_path / "root", Ref("ip.top/1.0"), _LIB)
    write_files(
        path.parent,
        {
            "sources.yaml": _FILES,
            "top.sv": "module top; leaf i(); absent c(); int q = oops; endmodule\n",
        },
    )
    locked_recipe(catalog, path)
    cfg = tmp_path / "vectra.yaml"
    cfg.write_text("{}\n")
    result = CliRunner().invoke(
        _cli(catalog), ["--config", str(cfg), "slang", "top", "--recipe", str(path)]
    )
    assert result.exit_code == 1 and not result.stdout
    errors = capfd.readouterr().err
    assert errors.count("unknown module 'absent'") == 3
    assert "parts.svh:1:" in errors and "parts.svh:2:" in errors
    assert "top.sv:1:" in errors and "undeclared identifier 'oops'" in errors
    assert "Summary" not in result.stderr
    assert not (tmp_path / "slang.yaml").exists()


def test_progress_does_not_resolve_workspace_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = _workspace(tmp_path, monkeypatch)
    write_files(
        tmp_path / "library", {"sources.yaml": _FILES, "leaf.sv": _LEAF, "width.sv": _WIDTHS}
    )
    path = write_rtl_recipe(tmp_path / "root", Ref("ip.top/1.0"), _LIB)
    write_files(path.parent, {"sources.yaml": _FILES, "top.sv": _TOP})
    locked_recipe(catalog, path)
    cfg = tmp_path / "vectra.yaml"
    args = ["--config", str(cfg), "slang", "top", "--recipe", str(path)]
    app = _cli(catalog)
    outputs = set()
    for level in ("warning", "status", "debug"):
        cfg.write_text(f"log_level: {level}\n")
        with trace_operations() as trace:
            result = CliRunner().invoke(app, args, env={"CONAN_LOG_LEVEL": "quiet"})
        assert result.exit_code == 0, result.stderr
        assert [command[:2] for command in trace.commands] == [("install", str(path))]
        assert trace.recipe_reads == 1
        assert ("workspace=1, packaged=0" in result.stderr) is (level != "warning")
        outputs.add(result.stdout)
    assert len(outputs) == 1
