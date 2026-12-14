"""Ordering policies on the components of a single compilation unit."""

from pathlib import Path

import pytest
import typer
import yaml  # type: ignore[import-untyped]
from typer.testing import CliRunner

from tests.fixture_git import git_repository, git_upstream, write_files
from tests.helpers import MANUAL_ORDER, locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from vectra.api.catalog import Catalog
from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.rtl import source_list
from vectra.api.single_unit import sort_packages, validate_single_unit
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home
from vectra.tools.cli import ConfigOption, add_check_single_unit_command, add_compile_inputs_command

_FILES = "filesets: {rtl: {add: ['*.sv']}}\ntargets: {default: {filesets: [rtl]}}\n"
_LIB = '    requires_packages = ("ip.library/1.0",)\n'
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


@pytest.mark.parametrize("root_mode", ["none", "packages"])
def test_root_controls_package_order_for_all_components(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_mode: str
) -> None:
    library = tmp_path / "library"
    write_files(
        library,
        {
            "sources.yaml": _FILES,
            "vectra.yaml": "ordering: packages\n",
            "leaf.sv": _LEAF,
            "width.sv": _WIDTHS,
        },
    )
    catalog = _workspace(tmp_path, monkeypatch)
    root = tmp_path / "root"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(root, {"sources.yaml": _FILES, "top.sv": _TOP})
    recipe = locked_recipe(catalog, path)
    config = VectraConfig.model_validate({"ordering": root_mode})
    sorted_files = (library / "width.sv", library / "leaf.sv", root / "top.sv")
    expected = (
        sorted_files
        if root_mode == "packages"
        else (library / "leaf.sv", library / "width.sv", root / "top.sv")
    )
    assert source_list(catalog, recipe, "top", config=config).files == expected
    raw = source_list(catalog, recipe, "top", config=MANUAL_ORDER)
    assert sort_packages(raw).files == sorted_files
    (root / "top.sv").write_text("module top; leaf dut(); logic [`ROOT_WIDTH:0] a; endmodule\n")
    (root / "width.sv").write_text("`define ROOT_WIDTH 3\n")
    resolved = source_list(catalog, recipe, "top", config=config)
    assert resolved.files == (*expected, root / "width.sv")
    assert any("ROOT_WIDTH" in msg for msg in validate_single_unit(resolved).diagnostics)


@pytest.mark.parametrize("local_mode", ["none", "not-a-valid-config"])
def test_root_packages_ignores_dependency_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, local_mode: str
) -> None:
    library = tmp_path / "library"
    write_files(
        library,
        {
            "sources.yaml": _FILES,
            "vectra.yaml": f"ordering: {local_mode}\n",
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
            "vectra.yaml": "log_file: ignored.log\nreports: {compile_inputs: true}\n",
        },
    )
    middle = tmp_path / "middle"
    write_rtl_recipe(middle, Ref("ip.middle/1.0"), _LIB)
    write_files(
        middle,
        {
            "sources.yaml": _FILES,
            "vectra.yaml": "ordering: packages\n",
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
    config = VectraConfig.model_validate({"ordering": "none"})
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
    write_files(library, {"vectra.yaml": "ordering: packages\nauto_incdirs: true\n"})
    write_files(
        library if checkout else library / "rtl",
        {"sources.yaml": _FILES, "leaf.sv": _LEAF, "width.sv": _WIDTHS, "inc/dep.vh": ""},
    )
    if checkout:
        git_repository(library)
        git_upstream(library, tmp_path / "library.git")
    locked_recipe(catalog, path, commit=checkout).publish(catalog)
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    root = tmp_path / "root"
    consumer = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(root, {"sources.yaml": _FILES, "top.sv": _TOP})
    config = VectraConfig.model_validate({"ordering": "none"})
    result = source_list(reader, locked_recipe(reader, consumer), "top", config=config)
    assert result.incdirs == (result.files[0].parent / "inc",)
    assert [item.name for item in result.files] == ["leaf.sv", "width.sv", "top.sv"]
    assert [item.name for item in sort_packages(result).files] == ["width.sv", "leaf.sv", "top.sv"]


def _cli(catalog: Catalog) -> typer.Typer:
    app = typer.Typer()

    @app.callback()
    def configure(config: ConfigOption = None) -> None:
        pass

    add_compile_inputs_command(app, catalog_factory=lambda _: catalog)
    add_check_single_unit_command(app, catalog_factory=lambda _: catalog)
    return app


@pytest.mark.parametrize("mode", ["packages", "none"])
def test_check_uses_the_generated_dependency_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    write_files(
        tmp_path / "library",
        {
            "sources.yaml": _FILES,
            "vectra.yaml": "ordering: packages\n",
            "leaf.sv": _LEAF,
            "width.sv": _WIDTHS,
        },
    )
    catalog = _workspace(tmp_path, monkeypatch)
    root = tmp_path / "root"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(root, {"sources.yaml": _FILES, "top.sv": _TOP})
    cfg = tmp_path / "vectra.yaml"
    cfg.write_text(f"ordering: {mode}\nreports: {{single_unit: true, directory: {tmp_path}}}\n")
    inputs = source_list(
        catalog, locked_recipe(catalog, path), "top", config=VectraConfig.load(cfg)
    )
    report = validate_single_unit(inputs)
    app = _cli(catalog)

    def invoke(command: str) -> dict[str, object]:
        result = CliRunner().invoke(
            app, ["--config", str(cfg), command, "top", "--recipe", str(path)]
        )
        assert result.exit_code == int(command == "check-single-unit" and mode == "none"), (
            result.output
        )
        return dict(yaml.safe_load((tmp_path / "single-unit.yaml").read_text()))

    generated = invoke("compile-inputs")
    checked = invoke("check-single-unit")
    assert generated["status"] == "prepared"
    assert checked["status"] == ("passed" if mode == "packages" else "failed")
    assert generated["output_files"] == checked["output_files"] == list(map(str, inputs.files))
    assert checked["order_errors"] == [
        item.record() for item in report.issues if item.group == "order_errors"
    ]
    assert checked["rollup"] == report.rollup
    assert bool(report.order_errors) is (mode == "none")
    assert not report.design_errors


def test_check_rolls_up_local_and_inherited_causes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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
    cfg.write_text(f"reports: {{single_unit: true, directory: {tmp_path}}}\n")
    result = CliRunner().invoke(
        _cli(catalog), ["--config", str(cfg), "check-single-unit", "top", "--recipe", str(path)]
    )
    assert result.exit_code == 1 and not result.stdout
    report = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    summary = report["rollup"]
    assert summary["errors"] == 4, result.stderr
    assert summary["by_origin"]["local"]["errors"] == 2
    assert summary["by_origin"]["inherited"]["errors"] == 2
    assert {row["component"]: row["errors"] for row in summary["by_component"]} == {
        "ip.library/1.0": 2,
        "ip.top/1.0": 2,
    }
    assert summary["by_cause"][0]["count"] == 3
    assert summary["by_cause"][0]["code"] == "UnknownModule"
    inherited = [e for e in report["order_errors"] if e["origin"] == "inherited"]
    assert {e["line"] for e in inherited} == {1, 2}
    assert all(e["file"] == str(library / "parts.svh") and e["column"] == 1 for e in inherited)
    assert report["design_errors"][0]["component"] == "ip.top/1.0"
    assert "module top;" not in report["design_errors"][0]["message"]
    assert "UnknownModule x 2" in result.stderr
    assert "3 x UnknownModule" in result.stderr
    assert "Summary  errors=4" in result.stderr
    assert "ip.library/1.0 (inherited)" in result.stderr
    assert "ip.top/1.0 (local)" in result.stderr
    assert result.stderr.rindex("Summary") > result.stderr.index("Design errors")
    assert "Unused analysis skipped" in result.stderr


def test_workspace_dependencies_use_their_own_testbench_patterns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = _workspace(tmp_path, monkeypatch)
    library = tmp_path / "library"
    root = tmp_path / "root"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), _LIB)
    write_files(
        root,
        {
            "sources.yaml": "testbench_patterns: ['*_test']\n"
            "filesets: {testbench: {add: [.]}}\ntargets: {sim: {filesets: [testbench]}}\n",
            "app_test.sv": "module app_test; lib_bench inst(); endmodule\n",
        },
    )
    write_files(
        library,
        {
            "sources.yaml": "testbench_patterns: ['*_bench']\n"
            "filesets: {testbench: {add: [.]}}\ntargets: {verif: {filesets: [testbench]}}\n",
            "lib_bench.sv": "module lib_bench; endmodule\n",
            "helper_test.sv": "module helper; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    inputs = source_list(catalog, recipe, target="sim")
    assert inputs.tops == ("app_test",)
    assert library / "lib_bench.sv" in inputs.files
    (library / "lib_bench.sv").write_text("module renamed; endmodule\n")
    with pytest.raises(InvalidPackage, match=r"No RTL declarations for 'lib_bench'.*ip\.library"):
        source_list(catalog, recipe, target="sim")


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
    args = ["--config", str(cfg), "compile-inputs", "top", "--recipe", str(path)]
    app = _cli(catalog)
    outputs = set()
    for level in ("warning", "status", "debug"):
        cfg.write_text(f"log_level: {level}\nnarrow: true\n")
        with trace_operations() as trace:
            result = CliRunner().invoke(app, args, env={"CONAN_LOG_LEVEL": "quiet"})
        assert result.exit_code == 0, result.stderr
        assert [command[:2] for command in trace.commands] == [("graph", "info")]
        assert trace.recipe_reads == 1
        assert ("workspace=1, packaged=0" in result.stderr) is (level != "warning")
        outputs.add(result.stdout)
    assert len(outputs) == 1
