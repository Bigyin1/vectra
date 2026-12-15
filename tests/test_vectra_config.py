"""Flow-independent diagnostics and RTL reports through the public entry points."""

import logging
from pathlib import Path
from typing import Any

import pytest
import typer
import yaml  # type: ignore[import-untyped]
from rich.text import Text
from typer.testing import CliRunner

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.rtl_corpus.projects import materialize
from vectra.api.catalog import Catalog
from vectra.api.config import LoggingOptions, LogLevel, RtlOptions, SlangOptions, VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.rtl import BuildContext, source_list
from vectra.api.slang import run_slang
from vectra.testing.configuration import configured_home
from vectra.tools.cli import (
    ConfigOption,
    LogFileOption,
    LogLevelOption,
    add_slang_command,
    vectra_config,
)


@pytest.mark.parametrize("contents", ["", "{}", "logging: {}\nrtl: {}\nslang: {}\ndiagnostics: {}"])
def test_empty_sections_preserve_defaults(tmp_path: Path, contents: str) -> None:
    path = tmp_path / "vectra.yaml"
    path.write_text(contents)
    config = VectraConfig.load(path)
    assert config == VectraConfig()
    assert config.logging.level is None and config.logging.file is None
    assert config.rtl.single_unit and config.rtl.sort_packages
    assert not config.rtl.auto_incdirs
    assert config.slang.tool_cwd == Path(".")


def test_flat_settings_report_all_destinations(tmp_path: Path) -> None:
    path = tmp_path / "vectra.yaml"
    path.write_text("""\
log_level: debug
log_file: run.log
auto_incdirs: true
single_unit: false
sort_packages: true
tool_cwd: null
rtl: {sort_packages: false}
""")
    with pytest.raises(InvalidPackage) as error:
        VectraConfig.load(path)
    for move in (
        "log_level -> logging.level",
        "log_file -> logging.file",
        "auto_incdirs -> rtl.auto_incdirs",
        "single_unit -> rtl.single_unit",
        "sort_packages -> rtl.sort_packages",
        "tool_cwd -> slang.tool_cwd",
    ):
        assert move in str(error.value)


@pytest.mark.parametrize("config_first", [False, True])
def test_cli_overrides_nested_logging_only(tmp_path: Path, *, config_first: bool) -> None:
    path = tmp_path / "vectra.yaml"
    path.write_text("""\
logging: {level: debug, file: missing/directory/run.log}
rtl: {sort_packages: false}
slang: {tool_cwd: null}
diagnostics: {max_items: 3}
simulation: {tool: xcelium}
""")
    app = typer.Typer()
    selected: list[VectraConfig] = []

    @app.callback()
    def configure(
        config: ConfigOption = None, level: LogLevelOption = None, output: LogFileOption = None
    ) -> None:
        pass

    @app.command()
    def show(ctx: typer.Context) -> None:
        selected.append(vectra_config(ctx))

    log = tmp_path / "explicit.log"
    settings = ["--config", str(path)]
    flags = ["--log-file", str(log), "--log-level", "quiet"]
    args = settings + flags if config_first else flags + settings
    result = CliRunner().invoke(app, [*args, "show"])
    assert result.exit_code == 0, result.output
    (config,) = selected
    assert config.logging == LoggingOptions(level=LogLevel.QUIET, file=log)
    assert not config.rtl.sort_packages and config.rtl.single_unit
    assert config.slang.tool_cwd is None
    assert config.diagnostics.max_items == 3
    assert config.model_extra == {"simulation": {"tool": "xcelium"}}


@pytest.mark.parametrize("scale", ["1ps/1ns", "2ns/1ps", "bogus"])
def test_invalid_timescale_names_the_config_setting(tmp_path: Path, scale: str) -> None:
    path = tmp_path / "vectra.yaml"
    path.write_text(f"slang: {{timescale: {scale}}}\n")
    with pytest.raises(InvalidPackage, match="timescale"):
        VectraConfig.load(path)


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
        "-o",
        str(tmp_path / "slang.yaml"),
    ]
    config.write_text("{}\n")
    assert CliRunner().invoke(app, args).exit_code == 0
    config.write_text("slang: {timescale: null}\n")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1
    assert "does not have a time scale defined" in result.stderr


def test_limits_only_shorten_displayed_errors(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(tmp_path / "project", Ref("demo.errors/1.0"))
    write_files(
        path.parent,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top]}}\n",
            "top.sv": "module top; missing_one a(); missing_two b(); endmodule\n",
            "extra.sv": "module extra; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    log = tmp_path / "vectra.log"
    config = tmp_path / "vectra.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "logging": {"file": str(log), "level": "debug"},
                "slang": {"report": str(tmp_path / "slang.yaml")},
                "diagnostics": {"max_items": 1, "max_errors": 1},
            }
        )
    )
    app = typer.Typer()

    @app.callback()
    def configure(settings: ConfigOption = None) -> None:
        pass

    add_slang_command(app, catalog_factory=lambda _: catalog)
    result = CliRunner().invoke(app, ["--config", str(config), "slang", "--recipe", str(path)])
    assert result.exit_code == 1
    assert "(+1 more error group)" in result.stderr
    unit = yaml.safe_load((tmp_path / "slang.yaml").read_text())
    assert unit["status"] == "failed"
    assert len(unit["order_errors"]) == unit["rollup"]["errors"] == 2
    text = log.read_text()
    assert "(+1 more)" in text and "file://" in text
    assert f"run_id={unit['run_id']}" in text and "slang.yaml" in text
    assert source_list(catalog, recipe).files
    assert log.read_text() == text
    assert yaml.safe_load((tmp_path / "slang.yaml").read_text()) == unit


@pytest.mark.parametrize("override", [True, False])
def test_custom_flow_owns_context_and_cli_log_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, override: bool
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = materialize("scoped-port", tmp_path / "project")
    recipe = locked_recipe(catalog, path)
    monkeypatch.chdir(tmp_path)
    Path("vectra.yaml").write_text("""\
logging:
  level: debug
  file: configured.log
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


def test_flow_log_file_keeps_package_warnings_visible_without_handlers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(tmp_path / "project", Ref("demo.words/1.0"))
    write_files(
        path.parent,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top]}}\n",
            "top.sv": "module top; endmodule\n",
            "config.sv": "`define ENABLED\n",
            "words.sv": "`ifdef ENABLED\npackage words; endpackage\n`endif\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    log = tmp_path / "run.log"
    logger = logging.getLogger("vectra")
    monkeypatch.setattr(logger, "propagate", False)
    monkeypatch.setattr(logger, "handlers", [])
    source_list(catalog, recipe, config=VectraConfig(logging=LoggingOptions(file=log)))
    assert "changes active syntax" in capsys.readouterr().err
    assert "changes active syntax" in log.read_text()
    assert not logger.handlers


def _slang_report(
    catalog: Catalog, path: Path, directory: Path, settings: str = "", *args: str
) -> dict[str, Any]:
    app = typer.Typer()

    @app.callback()
    def configure(config: ConfigOption = None) -> None:
        pass

    add_slang_command(app, catalog_factory=lambda _: catalog)
    cfg = directory / "check.yaml"
    cfg.write_text(settings)
    output = directory / "result.yaml"
    result = CliRunner().invoke(
        app, ["--config", str(cfg), "slang", "--recipe", str(path), "-o", str(output), *args]
    )
    assert result.exit_code in (0, 1) and output.is_file(), result.output
    return dict(yaml.safe_load(output.read_text()))


def test_single_unit_reports_group_boundaries_and_positions(tmp_path: Path) -> None:
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("demo.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  spares: {add: [spare.sv]}
  rtl: {add: [rtl/a_words.svh, "rtl/*.sv*", rtl, top.sv], incdirs: [inc, inc/sub, shadow]}
targets:
  synth: {filesets: [spares, rtl], tops: [top]}
""",
            "spare.sv": "module spare; endmodule\n",
            "rtl/a_words.svh": "package words; typedef base::word_t t; endpackage\n",
            "rtl/b_base.sv": '`include "sub/defs.svh"\n`include "defs.svh"\n'
            "package base; typedef logic [`W-1:0] word_t; endpackage\n",
            "inc/sub/defs.svh": '`ifndef DONE\n`define DONE\n`include "width.vh"\n`endif\n',
            "inc/sub/width.vh": "`define W 4\n",
            "shadow/width.vh": "`define W 8\n",
            "top.sv": "module top; words::t a; endmodule\n",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    locked_recipe(catalog, path)
    unit = _slang_report(catalog, path, tmp_path, "slang: {tool_cwd: null}", "-t", "synth")
    assert [(item["fileset"], item["add"]) for item in unit["source_groups"]] == [
        ("spares", ["spare.sv"]),
        ("rtl", ["rtl/a_words.svh", "rtl/*.sv*", "rtl", "top.sv"]),
    ]
    assert unit["timings_ms"]["dependency_graph"] <= unit["timings_ms"]["package_order"]
    assert unit["package_moves"] == [
        {
            "file": str(root / "rtl/b_base.sv"),
            "from": 3,
            "to": 2,
            "reason": "package dependency order",
        },
        {
            "file": str(root / "rtl/a_words.svh"),
            "from": 2,
            "to": 3,
            "reason": "package dependency order",
        },
    ]
    assert unit["output_files"][:2] == [str(root / "spare.sv"), str(root / "rtl/b_base.sv")]
    assert [event["status"] for event in unit["includes"]] == ["loaded", "loaded", "skipped"]
    assert unit["includes"][1] == {
        "source": str(root / "inc/sub/defs.svh"),
        "line": 3,
        "include": "width.vh",
        "status": "loaded",
        "resolved": str(root / "inc/sub/width.vh"),
        "directory": str(root / "inc/sub"),
        "local": True,
    }
    assert unit["includes"][2]["resolved"] == str(root / "inc/sub/defs.svh")
    assert unit["includes"][2]["directory"] == str(root / "inc/sub")


def test_report_replaces_previous_success_on_input_errors(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "ip"
    recipe = write_rtl_recipe(root, Ref("ip.design/1.0"))
    config = tmp_path / "vectra.yaml"
    config.write_text(f"slang: {{report: {tmp_path}/slang.yaml}}\n")
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: [defs.svh, pp.sv]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top]}}\n",
            "defs.svh": "`define ENABLE\n",
            "pp.sv": "`ifdef ENABLE\nmodule top; endmodule\n`endif\n",
        },
    )
    locked_recipe(catalog, recipe)
    app = typer.Typer()

    @app.callback()
    def configure(settings: ConfigOption = None) -> None:
        pass

    add_slang_command(app, catalog_factory=lambda _: catalog)
    args = ["--config", str(config), "slang", "--recipe", str(recipe)]
    report = tmp_path / "slang.yaml"
    assert CliRunner().invoke(app, args).exit_code == 0
    assert yaml.safe_load(report.read_text())["status"] == "passed"
    (root / "pp.sv").write_text("package p; endpackage\n" + (root / "pp.sv").read_text())
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1
    assert "Moving packages changes active syntax" in result.stderr
    unit = yaml.safe_load(report.read_text())
    assert unit["status"] == "failed" and unit["order_warnings"]
    assert "No RTL declarations" in unit["order_errors"][0]["message"]
    (root / "pp.sv").write_text('`include "missing.svh"\n')
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1
    assert "missing.svh" in result.stderr and "No RTL declarations" in result.stderr
    assert "missing.svh" in report.read_text()
    (root / "pp.sv").unlink()
    assert CliRunner().invoke(app, args).exit_code == 1
    failed = yaml.safe_load(report.read_text())
    assert failed["run_id"] != unit["run_id"]
    assert failed["status"] == "failed"
    assert "pp.sv" in failed["order_errors"][0]["message"]
    assert failed["rollup"]["errors"] == 1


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
    assert "missing_cell" in str(run_slang(shared).diagnostics)
    settings = tmp_path / "vectra.yaml"
    settings.write_text("rtl:\n  single_unit: false\n  sort_packages: true\n")
    separate = source_list(catalog, recipe, config=VectraConfig.load(settings))
    assert not separate.single_unit
    assert [file.name for file in separate.files] == ["words.sv", "defs.sv", "top.sv", "unused.sv"]
    assert not run_slang(separate).diagnostics


def test_report_keeps_move_warning_even_when_console_is_quiet(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(tmp_path / "project", Ref("demo.moved/1.0"))
    write_files(
        path.parent,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top]}}\n",
            "define.sv": "`define WIDTH 4\n",
            "words.sv": "package words; typedef logic [`WIDTH:0] word_t; endpackage\n",
            "top.sv": "module top; endmodule\n",
        },
    )
    locked_recipe(catalog, path)
    report = _slang_report(catalog, path, tmp_path, "logging:\n  level: quiet")
    issue = next(e for e in report["order_warnings"] if e["code"] == "MacroBecameUndefined")
    assert issue["file"] == str(path.parent / "words.sv")
    assert issue["component"] == "demo.moved/1.0"
    assert "WIDTH" in issue["message"] and "defined later" in issue["hint"]


def test_unit_report_bounds_each_section_and_debug_restores_all(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("demo.bounds/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: [top.sv, a.sv, b.sv], incdirs: [inc]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top]}}\n",
            "inc/first.vh": "",
            "inc/second.vh": "",
            "top.sv": '`include "first.vh"\n`include "second.vh"\n'
            "`define A 3\n`define B 7\n"
            "module top; logic [3:0] a,b; logic [7:0] c; assign a=c; assign b=c; endmodule\n",
            "a.sv": "package a_pkg; typedef logic [`A:0] a_t; endpackage\n",
            "b.sv": "package b_pkg; typedef logic [`B:0] b_t; endpackage\n",
        },
    )
    locked_recipe(catalog, path)
    reports = [
        _slang_report(
            catalog,
            path,
            tmp_path,
            f"logging:\n  level: {level}\ndiagnostics: {{max_items: 1}}\n"
            "slang: {warnings: true}\n",
        )
        for level in ("warning", "debug")
    ]
    limited, full = reports
    assert limited["rollup"] == full["rollup"]
    assert limited["order_errors"] == full["order_errors"]
    assert len(limited["order_errors"]) >= 2
    for key in ("includes", "package_moves", "order_warnings", "design_warnings"):
        assert len(full[key]) > 1, key
        assert limited[key] == full[key][:1]
        assert limited[f"{key}_omitted"] == len(full[key]) - 1
        assert full[f"{key}_omitted"] == 0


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
        "-o",
        str(tmp_path / "slang.yaml"),
    ]


@pytest.mark.parametrize("level", ["warning", "debug"])
def test_compiler_warnings_are_opt_in_even_with_debug_logs(tmp_path: Path, level: str) -> None:
    app, args = _width_check(tmp_path)
    (tmp_path / "vectra.yaml").write_text(f"logging:\n  level: {level}\n")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0 and "truncates" not in result.stderr
    assert "Summary  errors=0  warnings=0" in result.stderr
    unit = yaml.safe_load((tmp_path / "slang.yaml").read_text())
    assert unit["rollup"]["warnings"] == 0
    assert "design_warnings" not in unit


def test_design_warning_display_is_bounded_but_totals_are_complete(tmp_path: Path) -> None:
    app, args = _width_check(tmp_path)
    cfg = tmp_path / "vectra.yaml"
    config = "diagnostics: {max_items: 1}\nslang: {warnings: true}\n"
    cfg.write_text(config)
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0 and "truncates" not in result.stderr
    assert "Summary  errors=0  warnings=2" in result.stderr
    unit = yaml.safe_load((tmp_path / "slang.yaml").read_text())
    assert unit["rollup"]["warnings"] == 2
    assert unit["design_warnings_omitted"] == len(unit["design_warnings"]) == 1
    cfg.write_text(config + "logging:\n  level: debug\n")
    debug = CliRunner().invoke(app, args)
    assert debug.exit_code == 0 and "truncates" in debug.stderr
    full = yaml.safe_load((tmp_path / "slang.yaml").read_text())
    assert full["rollup"] == unit["rollup"]
    assert full["design_warnings_omitted"] == 0
    assert len(full["design_warnings"]) == 2


def test_slang_settings_and_cli_report_are_independent_of_source_generation(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("demo.inputs/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: ['*.sv'], incdirs: [inc], vlibs: [lib]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top]}}\n",
            "top.sv": "module top; import words::*; missing u(); endmodule\n",
            "unused.sv": "module unused; endmodule\n",
            "words.sv": "package words; endpackage\n",
            "lib/spare.v": "module spare; endmodule\n",
            "inc/spare.svh": "",
        },
    )
    recipe = locked_recipe(catalog, path)
    destination = tmp_path / "custom.yaml"
    settings = (
        f"slang:\n  report: {destination}\n  timescale: 10ns/1ps\n"
        "  compat_vcs: true\n  args: [--ignore-unknown-modules]\n"
    )
    (tmp_path / "vectra.yaml").write_text(settings)

    config = VectraConfig.load(tmp_path / "vectra.yaml")
    normal = source_list(catalog, recipe)
    assert [issue.code for issue in run_slang(normal).issues] == ["UnknownModule"]
    inputs = source_list(catalog, recipe, config=config)
    assert inputs.files == normal.files == (root / "words.sv", root / "top.sv", root / "unused.sv")
    assert inputs.vlibs == (root / "lib",)
    assert inputs.incdirs == (root / "inc",)
    assert not run_slang(inputs).diagnostics
    assert not destination.exists()
    report = _slang_report(catalog, path, tmp_path, settings)
    assert report["status"] == "passed"
    assert report["options"]["sort_packages"] is True
    assert report["options"]["compat_vcs"] is True
    assert report["options"]["args"] == list(config.slang.args)
    assert report["timescale"] == "10ns/1ps"
    assert "tool_cwd" not in report["options"]
    assert report["tool_cwd"] == str(Path.cwd())
    assert report["output_files"] == list(map(str, inputs.files))
    assert report["incdirs"] == [str(root / "inc")]
    assert report["vlibs"] == [str(root / "lib")]
    assert not destination.exists()


@pytest.mark.parametrize("flag", ["--top=other", "-v", "other.sv", "--single-unit"])
def test_slang_args_cannot_replace_the_selected_inputs(tmp_path: Path, flag: str) -> None:
    cfg = tmp_path / "vectra.yaml"
    cfg.write_text(f"slang: {{args: ['{flag}']}}\n")
    with pytest.raises(InvalidPackage, match="Unsupported Slang option"):
        VectraConfig.load(cfg)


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
            "targets: {sim: {filesets: [testbench]}}\n",
            "tb_fifo.sv": '`include "top.svh"\nmodule `NAME; endmodule\n',
            "words.sv": "package words; endpackage\n",
            "top.svh": "`define NAME local_top\n",
            "inc/top.svh": "`define NAME tb_fifo\n",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    manual = VectraConfig(
        slang=SlangOptions(tool_cwd=None), rtl=RtlOptions(sort_packages=sort_packages)
    )
    assert not manual.slang.compat_vcs
    with pytest.raises(InvalidPackage, match="No RTL declarations for 'tb_fifo'"):
        source_list(catalog, recipe, target="sim", config=manual)
    assert source_list(catalog, recipe, "local_top", target="sim", config=manual).tops == (
        "local_top",
    )

    settings = (
        f"rtl:\n  sort_packages: {sort_packages}\nslang:\n  tool_cwd: null\n  compat_vcs: true\n"
    )
    report = _slang_report(catalog, path, tmp_path, settings, "-t", "sim")
    assert report["status"] == "passed"
    assert report["tops"] == ["tb_fifo"]
    assert report["includes"][0]["resolved"] == str(root / "inc/top.svh")


@pytest.mark.parametrize(
    "options",
    ["compat_vcs: 'false'", "compat_vcs: true, args: [--compat=all]", "args: [--compat=vcs]"],
)
def test_invalid_compat_vcs_configuration(tmp_path: Path, options: str) -> None:
    cfg = tmp_path / "vectra.yaml"
    cfg.write_text(f"slang: {{{options}}}\n")
    with pytest.raises(InvalidPackage, match="compat_vcs"):
        VectraConfig.load(cfg)


def test_vcs_include_order_also_applies_to_omitted_models(tmp_path: Path) -> None:
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("demo.models/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets:\n  rtl: {add: [top.sv], incdirs: [inc]}\n"
            "  models: {add: [models]}\ntargets: {default: {filesets: [rtl], tops: [top]}}\n",
            "top.sv": "module top; cell_model u(); endmodule\n",
            "inc/name.svh": "`define NAME cell_model\n",
            "models/name.svh": "`define NAME other_model\n",
            "models/cell.sv": '`include "name.svh"\nmodule `NAME; endmodule\n',
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    locked_recipe(catalog, path)
    report = _slang_report(catalog, path, tmp_path, "slang: {tool_cwd: null, compat_vcs: true}\n")
    assert report["status"] == "passed"
    assert report["suppressed_modules"] == {"cell_model": "demo.models/1.0/models"}


def test_slang_exit_code_and_report_follow_driver_severity(tmp_path: Path) -> None:
    app, args = _width_check(tmp_path)
    (tmp_path / "project/top.sv").write_text(
        "module top; logic [3:0] a; wire x=a[5]; initial $finish(4); endmodule\n"
    )
    config = tmp_path / "vectra.yaml"
    report = tmp_path / "slang.yaml"
    config.write_text("slang: {warnings: false}\n")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1, result.output
    assert "error:" in result.stderr
    unit = yaml.safe_load(report.read_text())
    assert unit["status"] == "failed"
    assert [issue["code"] for issue in unit["design_errors"]] == ["IndexOOB"]

    config.write_text("slang: {compat_vcs: true, warnings: true}\n")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    unit = yaml.safe_load(report.read_text())
    assert unit["status"] == "passed"
    assert [issue["code"] for issue in unit["design_warnings"]] == ["IndexOOB"]
