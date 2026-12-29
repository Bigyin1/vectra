"""Flow-independent diagnostics and RTL configuration through the public entry points."""

from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]
from rich.text import Text
from typer.testing import CliRunner

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
from vectra._internal.rtl.inputs import source_list
from vectra._internal.rtl.sources.manifest import RtlOptions
from vectra._internal.rtl.tools.slang import run_slang
from vectra.testing.configuration import configured_home
from vectra.tools.main import app


def test_slang_can_require_explicit_timescales(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = write_rtl_recipe(tmp_path / "project", Ref("demo.times/1.0"))
    write_files(
        recipe.parent,
        {
            "sources.yaml": "filesets: {rtl: [.]}\n"
            "targets:\n"
            "  synth: {filesets: [rtl], tops: [top]}\n"
            "  sim:\n"
            "    filesets: [rtl]\n"
            "    tops: [top]\n"
            "    tools:\n"
            "      slang: {slang_options: [--timescale, 1ns/1ps]}\n"
            "      xcelium: {single_unit: false}\n",
            "a.sv": "module leaf; endmodule\n",
            "top.sv": "`timescale 10ns/1ns\nmodule top; leaf child(); endmodule\n",
        },
    )
    locked_recipe(catalog, recipe)
    args = ["--conan-home", str(catalog._client.home), "slang", "--recipe", str(recipe)]
    assert CliRunner().invoke(app, [*args, "-t", "sim"]).exit_code == 0
    assert CliRunner().invoke(app, [*args, "-t", "synth"]).exit_code == 1
    extra = ["--slang_options=--timescale", "--slang_options=1ns/1ps"]
    assert CliRunner().invoke(app, [*args, "-t", "synth", *extra]).exit_code == 0
    assert not (tmp_path / ".vectra/reports").exists()


def test_compilation_mode_survives_package_moves(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.units/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: [.]}\n"
            "targets: {synth: {filesets: [rtl], tops: [top], defines: [BUILD]}}\n",
            "defs.sv": "`define LOCAL_ONLY\n",
            "top.sv": "`ifdef BUILD\nmodule top; import words::*; word_t word;\n"
            "`ifdef LOCAL_ONLY\nmissing_cell leaked();\n`endif\nendmodule\n`endif\n",
            "unused.sv": "module unused; endmodule\n",
            "words.sv": "`ifdef BUILD\npackage words; typedef logic word_t; endpackage\n`endif\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    shared = source_list(catalog, recipe)
    assert not run_slang(shared)
    manifest = root / "sources.yaml"
    data = yaml.safe_load(manifest.read_text())
    data["targets"]["synth"]["tools"] = {"slang": {"single_unit": False}}
    manifest.write_text(yaml.safe_dump(data))
    separate = source_list(catalog, recipe)
    assert separate.files == shared.files
    assert [file.name for file in separate.files] == ["words.sv", "defs.sv", "top.sv", "unused.sv"]
    assert run_slang(separate)


def _width_check(tmp_path: Path) -> list[str]:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(tmp_path / "project", Ref("demo.widths/1.0"))
    write_files(
        path.parent,
        {
            "sources.yaml": "filesets: {rtl: [.]}\n"
            "targets: {synth: {filesets: [rtl], tops: [top]}}\n",
            "top.sv": "module top; logic [3:0] a,b; logic [7:0] c;"
            " assign a=c; assign b=c; endmodule\n",
        },
    )
    locked_recipe(catalog, path)
    return ["--conan-home", str(catalog._client.home), "slang", "--recipe", str(path)]


@pytest.mark.parametrize("level", ["warning", "debug"])
def test_slang_flags_control_diagnostics_independently_of_vectra_logging(
    tmp_path: Path, level: str, capfd: pytest.CaptureFixture[str]
) -> None:
    args = ["--log-level", level, *_width_check(tmp_path)]
    cfg = tmp_path / "project/sources.yaml"
    data = yaml.safe_load(cfg.read_text())
    target = data["targets"]["synth"]
    target["tools"] = {"slang": {"slang_options": ["-Werror=width-trunc"]}}
    cfg.write_text(yaml.safe_dump(data))
    assert CliRunner().invoke(app, args).exit_code == 1
    assert "truncates" in capfd.readouterr().err
    target["tools"]["slang"]["slang_options"] = ["-Wnone"]
    cfg.write_text(yaml.safe_dump(data))
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0
    assert result.stdout == "Slang check passed\n"
    assert "truncates" not in capfd.readouterr().err
    assert not (tmp_path / "slang.yaml").exists()


@pytest.mark.parametrize("sort_packages", [False, True])
def test_vcs_compatibility_applies_to_top_selection_and_check(
    tmp_path: Path, sort_packages: bool
) -> None:
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("demo.includes/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets:\n"
            "  testbench: {files: [tb_fifo.sv, words.sv], incdirs: [inc]}\n"
            "targets:\n  sim:\n    filesets: [testbench]\n    tops: [tb_fifo]\n"
            "    tools: {slang: {tool_cwd: null}}\n",
            "tb_fifo.sv": '`include "top.svh"\nmodule `NAME; endmodule\n',
            "words.sv": "package words; endpackage\n",
            "top.svh": "`define NAME local_top\n",
            "inc/top.svh": "`define NAME tb_fifo\n",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    manual = RtlOptions(sort_packages=sort_packages)
    inputs = source_list(catalog, recipe, target="sim", config=manual)
    assert inputs.tops == ("tb_fifo",)
    assert not run_slang(inputs)
    assert run_slang(inputs, args=["--compat", "vcs"])
    assert source_list(catalog, recipe, "local_top", target="sim", config=manual).tops == (
        "local_top",
    )


def test_cli_source_log_and_recipe_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(tmp_path / "ip", Ref("demo.log/1.0"))
    manifest = path.parent / "sources.yaml"
    manifest.write_text(
        "filesets: {rtl: [top.sv]}\n"
        "targets:\n  synth:\n    filesets: [rtl]\n    tops: [top]\n"
        "    tools: {vcs: {vcs_options: [-full64], single_unit: false}}\n"
    )
    (path.parent / "top.sv").write_text("module top; endmodule\n")
    locked_recipe(catalog, path)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sources.yaml").write_text("invalid: true\n")
    log = tmp_path / "vectra.log"
    result = CliRunner().invoke(
        app,
        [
            "--conan-home",
            str(catalog._client.home),
            "--log-level",
            "debug",
            "--log-file",
            str(log),
            "rtl",
            "sources",
            "--recipe",
            str(path),
            "--format",
            "yaml",
        ],
    )
    assert result.exit_code == 0, (result.exception, result.stderr)
    exported = yaml.safe_load(result.stdout)
    assert "single_unit" not in exported
    assert exported["tools"] == {"vcs": {"vcs_options": ["-full64"], "single_unit": False}}
    assert log.read_text() == Text.from_ansi(result.stderr).plain
    assert manifest.as_uri() in log.read_text()
    assert result.stderr.count("RTL resolution:") == 1
    plain = CliRunner().invoke(
        app,
        [
            "--conan-home",
            str(catalog._client.home),
            "--no-file-links",
            "--log-level",
            "debug",
            "--log-file",
            str(tmp_path / "plain.log"),
            "rtl",
            "sources",
            "--recipe",
            str(path),
        ],
    )
    assert plain.exit_code == 0 and manifest.as_uri() not in plain.stderr
    assert str(manifest) in plain.stderr
