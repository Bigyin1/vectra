"""Flow-independent diagnostics and RTL configuration through the public entry points."""

from pathlib import Path

import pytest
import typer
from rich.text import Text
from typer.testing import CliRunner

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.rtl_corpus.projects import materialize
from vectra._internal.config import VectraConfig
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
from vectra._internal.rtl.inputs import BuildContext, source_list
from vectra._internal.rtl.slang import run_slang
from vectra.testing.configuration import configured_home
from vectra.tools.cli import (
    ConfigOption,
    LogFileOption,
    add_slang_command,
    vectra_config,
)


def test_slang_can_require_explicit_timescales(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = write_rtl_recipe(tmp_path / "project", Ref("demo.times/1.0"))
    write_files(
        recipe.parent,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top]}}\n",
            "a.sv": "module leaf; endmodule\n",
            "top.sv": "`timescale 10ns/1ns\nmodule top; leaf child(); endmodule\n",
        },
    )
    locked_recipe(catalog, recipe)
    app = typer.Typer()

    @app.callback()
    def configure(settings: ConfigOption = None) -> None:
        pass

    add_slang_command(app, catalog_factory=lambda _: catalog)
    config = tmp_path / "vectra.yaml"
    args = [
        "--config",
        str(config),
        "slang",
        "--recipe",
        str(recipe),
    ]
    config.write_text("slang: {args: [--timescale, 1ns/1ps]}\n")
    assert CliRunner().invoke(app, args).exit_code == 0
    config.write_text("{}\n")
    assert CliRunner().invoke(app, args).exit_code == 1
    assert not (tmp_path / ".vectra/reports").exists()


@pytest.mark.parametrize("override", [True, False])
def test_custom_flow_owns_context_and_cli_log_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, override: bool
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = materialize("scoped-port", tmp_path / "project")
    recipe = locked_recipe(catalog, path)
    monkeypatch.chdir(tmp_path)
    Path("vectra.yaml").write_text("""\
log_level: debug
log_file: configured.log
my_flow: {vendor: custom}
diagnostics: {file_links: false}
""")
    app = typer.Typer()

    @app.callback()
    def configure(settings: ConfigOption = None, output: LogFileOption = None) -> None:
        pass

    @app.command()
    def elaborate(ctx: typer.Context) -> None:
        config = vectra_config(ctx)
        assert config.model_extra == {"my_flow": {"vendor": "custom"}}
        inputs = source_list(
            catalog,
            recipe,
            target="explicit",
            context=BuildContext(eda_vendor=config.model_extra["my_flow"]["vendor"]),
            config=config,
        )
        assert inputs.context == {"eda_vendor": "custom"}
        typer.echo("ok")

    args = ["--config", "vectra.yaml", "--log-file", "explicit.log"] if override else []
    result = CliRunner().invoke(app, [*args, "elaborate"])
    assert result.exit_code == 0, (result.exception, result.output)
    assert result.stdout == "ok\n"
    assert "file://" not in result.stderr
    assert result.stderr.count("RTL resolution:") == 1
    assert Path("configured.log").exists() is not override
    saved = Path("explicit.log" if override else "configured.log").read_text()
    assert saved == Text.from_ansi(result.stderr).plain
    assert not Path(".vectra/reports").exists()


def test_compilation_mode_survives_package_moves(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.units/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top], defines: [BUILD]}}\n",
            "defs.sv": "`define LOCAL_ONLY\n",
            "top.sv": "`ifdef BUILD\nmodule top; import words::*; word_t word;\n"
            "`ifdef LOCAL_ONLY\nmissing_cell leaked();\n`endif\nendmodule\n`endif\n",
            "unused.sv": "module unused; endmodule\n",
            "words.sv": "`ifdef BUILD\npackage words; typedef logic word_t; endpackage\n`endif\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    shared = source_list(catalog, recipe)
    assert shared.single_unit
    assert not run_slang(shared)
    settings = tmp_path / "vectra.yaml"
    settings.write_text("single_unit: false\nsort_packages: true\n")
    separate = source_list(catalog, recipe, config=VectraConfig.load(settings))
    assert not separate.single_unit
    assert [file.name for file in separate.files] == ["words.sv", "defs.sv", "top.sv", "unused.sv"]
    assert run_slang(separate)


def _width_check(tmp_path: Path) -> tuple[typer.Typer, list[str]]:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(tmp_path / "project", Ref("demo.widths/1.0"))
    write_files(
        path.parent,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top]}}\n",
            "top.sv": "module top; logic [3:0] a,b; logic [7:0] c;"
            " assign a=c; assign b=c; endmodule\n",
        },
    )
    locked_recipe(catalog, path)
    app = typer.Typer()

    @app.callback()
    def configure(settings: ConfigOption = None) -> None:
        pass

    add_slang_command(app, catalog_factory=lambda _: catalog)
    cfg = tmp_path / "vectra.yaml"
    return app, [
        "--config",
        str(cfg),
        "slang",
        "--recipe",
        str(path),
    ]


@pytest.mark.parametrize("level", ["warning", "debug"])
def test_slang_flags_control_diagnostics_independently_of_vectra_logging(
    tmp_path: Path, level: str, capfd: pytest.CaptureFixture[str]
) -> None:
    app, args = _width_check(tmp_path)
    cfg = tmp_path / "vectra.yaml"
    cfg.write_text(f"log_level: {level}\nslang: {{args: ['-Werror=width-trunc']}}\n")
    assert CliRunner().invoke(app, args).exit_code == 1
    assert "truncates" in capfd.readouterr().err
    cfg.write_text(f"log_level: {level}\nslang: {{args: ['-Wnone']}}\n")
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
            "sources.yaml": "filesets: {testbench: {add: [tb_fifo.sv, words.sv], incdirs: [inc]}}\n"
            "targets: {sim: {filesets: [testbench], tops: [tb_fifo]}}\n",
            "tb_fifo.sv": '`include "top.svh"\nmodule `NAME; endmodule\n',
            "words.sv": "package words; endpackage\n",
            "top.svh": "`define NAME local_top\n",
            "inc/top.svh": "`define NAME tb_fifo\n",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    manual = VectraConfig(tool_cwd=None, sort_packages=sort_packages)
    inputs = source_list(catalog, recipe, target="sim", config=manual)
    assert inputs.tops == ("tb_fifo",)
    assert not run_slang(inputs)
    assert run_slang(inputs, args=["--compat", "vcs"])
    assert source_list(catalog, recipe, "local_top", target="sim", config=manual).tops == (
        "local_top",
    )


def test_source_list_log_is_separate_from_driver_diagnostics(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(tmp_path / "ip", Ref("demo.log/1.0"))
    manifest = path.parent / "sources.yaml"
    manifest.write_text(
        "filesets: {rtl: {add: [top.sv]}}\ntargets: {default: {filesets: [rtl], tops: [top]}}\n"
    )
    (path.parent / "top.sv").write_text("module top; absent a(); endmodule\n")
    recipe = locked_recipe(catalog, path)
    log = tmp_path / "vectra.log"
    settings = VectraConfig.model_validate({"log_level": "debug", "log_file": log})
    inputs = source_list(catalog, recipe, config=settings)
    before = log.read_text()
    assert manifest.as_uri() in before
    assert not run_slang(inputs)
    assert "unknown module 'absent'" in capfd.readouterr().err
    assert log.read_text() == before
