"""Flow-independent diagnostics and RTL reports through the public entry points."""

import logging
from datetime import datetime, timezone
from pathlib import Path

import pytest
import typer
import yaml  # type: ignore[import-untyped]
from typer.testing import CliRunner

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from tests.rtl_corpus.projects import materialize
from vectra.api.catalog import Catalog
from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Ref
from vectra.api.rtl import BuildContext, source_list
from vectra.api.rtl import testbench_sources as resolve_benches
from vectra.api.single_unit import validate_single_unit
from vectra.api.workspace import Workspace
from vectra.testing.configuration import configured_home
from vectra.tools.cli import (
    ConfigOption,
    LogFileOption,
    add_check_single_unit_command,
    vectra_config,
)


@pytest.mark.parametrize("scale", ["1ps/1ns", "2ns/1ps", "bogus"])
def test_invalid_timescale_names_the_config_setting(tmp_path: Path, scale: str) -> None:
    path = tmp_path / "vectra.yaml"
    path.write_text(f"timescale: {scale}\n")
    with pytest.raises(InvalidPackage, match="timescale"):
        VectraConfig.load(path)


def test_check_single_unit_can_require_explicit_timescales(tmp_path: Path) -> None:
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

    add_check_single_unit_command(app, catalog_factory=lambda _: catalog)
    config = tmp_path / "vectra.yaml"
    args = ["--config", str(config), "check-single-unit", "--recipe", str(recipe)]
    config.write_text("{}\n")
    assert CliRunner().invoke(app, args).exit_code == 0
    config.write_text("timescale: null\n")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1
    assert "does not have a time scale defined" in result.stderr


def test_reports_follow_the_actual_compilation(tmp_path: Path) -> None:
    root = tmp_path / "project"
    path = write_rtl_recipe(
        root,
        Ref("ip.consumer/1.0"),
        '    options = {"tracks": [7, 9]}\n    default_options = {"tracks": 7}\n',
    )
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [rtl], vlibs: [lib], incdirs: [extra]}
  models: {add: [models]}
targets:
  synth: {filesets: [rtl], tops: [top]}
""",
            "rtl/top.sv": "module top; import words::*; word_t value; cell_model m(); endmodule\n",
            "rtl/unused.sv": "module unused; endmodule\n",
            "rtl/words.sv": "package words; typedef int word_t; endpackage\n",
            "models/gate.sv": "module cell_model; endmodule\n",
            "lib/spare.sv": "module spare; endmodule\n",
            "extra/unused.svh": "`define UNUSED\n",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    output = tmp_path / "reports"
    config = VectraConfig.model_validate(
        {
            "timescale": "10ns/1ps",
            "narrow": True,
            "reports": {
                "directory": output,
                "compile_inputs": True,
                "single_unit": True,
                "dependency_tree": True,
            },
        }
    )
    with trace_operations() as baseline:
        source_list(
            catalog,
            recipe,
            target="synth",
            config=config.model_copy(update={"reports": VectraConfig().reports}),
        )
    assert not output.exists()
    with trace_operations() as enabled:
        sources = source_list(catalog, recipe, target="synth", config=config)
    assert enabled.commands == baseline.commands
    inputs = yaml.safe_load((output / "compile-inputs.yaml").read_text())
    tree = yaml.safe_load((output / "dependency-tree.yaml").read_text())
    unit = yaml.safe_load((output / "single-unit.yaml").read_text())
    assert inputs["run_id"] == tree["run_id"] == unit["run_id"]
    assert inputs["started_at"] == tree["started_at"] == unit["started_at"]
    for snapshot in (inputs, tree, unit):
        assert datetime.fromisoformat(snapshot["generated_at"]).tzinfo == timezone.utc
        assert datetime.fromisoformat(snapshot["started_at"]).tzinfo == timezone.utc
    assert tree["packages"][tree["root"]]["options"] == {"tracks": "7"}
    assert unit["status"] == "prepared"
    assert unit["narrowing"]["status"] == "accepted"
    assert unit["narrowing"]["partial"] is False
    assert [attempt["mode"] for attempt in unit["narrowing"]["attempts"]] == ["full"]
    assert unit["timescale"] == inputs["timescale"] == sources.timescale == "10ns/1ps"
    assert unit["output_files"] == inputs["files"] == list(map(str, sources.files))
    assert "constraints" not in unit
    assert unit["package_moves"] == [
        {"file": str(root / "rtl/words.sv"), "from": 3, "to": 1, "reason": "package files first"}
    ]
    assert unit["statistics"] == {
        "files": {"before": 3, "after": 2, "reduction_pct": 33.33},
        "package_files": {"before": 1, "after": 1},
        "incdirs": {"before": 1, "after": 0, "reduction_pct": 100.0},
        "vlibs": {"before": 1, "after": 0, "reduction_pct": 100.0},
    }
    assert unit["package_files"] == [str(root / "rtl/words.sv")]
    assert unit["package_detection"] == "pyslang"
    assert unit["incdir_usage"] == {str(root / "extra"): "unused"}
    assert set(unit["timings_ms"]) == {
        "initial_compile",
        "package_order",
        "recompile",
        "diagnostics",
        "narrowing",
        "trial_compile",
    }
    assert all(0 <= ms <= unit["elapsed_ms"] for ms in unit["timings_ms"].values())
    assert unit["suppressed_modules"]["cell_model"].endswith("/models")
    assert unit["removed_files"] == [str(root / "rtl/unused.sv")]
    assert unit["removed_vlibs"] == [str(root / "lib")]
    assert unit["unused_incdirs"] == unit["removed_incdirs"] == [str(root / "extra")]
    assert inputs["incdirs"] == list(sources.incdirs) == []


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
                "log_file": str(log),
                "log_level": "debug",
                "diagnostics": {"max_items": 1, "max_errors": 1},
                "reports": {
                    "directory": str(tmp_path),
                    "single_unit": True,
                    "compile_inputs": True,
                },
            }
        )
    )
    app = typer.Typer()

    @app.callback()
    def configure(settings: ConfigOption = None) -> None:
        pass

    add_check_single_unit_command(app, catalog_factory=lambda _: catalog)
    result = CliRunner().invoke(
        app, ["--config", str(config), "check-single-unit", "--recipe", str(path)]
    )
    assert result.exit_code == 1
    assert "(+1 more error group)" in result.stderr
    unit = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert unit["status"] == "failed"
    assert len(unit["order_errors"]) == unit["rollup"]["errors"] == 2
    assert unit["unused_analysis"] == {"status": "skipped", "reason": "compilation_errors"}
    assert "unused_files" not in unit
    assert (
        unit["output_files"]
        == yaml.safe_load((tmp_path / "compile-inputs.yaml").read_text())["files"]
    )
    text = log.read_text()
    assert "(+1 more)" in text and "file://" in text
    assert f"run_id={unit['run_id']}" in text and "single-unit.yaml" in text
    assert source_list(catalog, recipe).files
    assert log.read_text() == text
    source_list(catalog, recipe, config=VectraConfig.load(config))
    prepared = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert prepared["status"] == "prepared"
    assert prepared["order_errors"] == unit["order_errors"]
    # A manually ordered library without tops needs no PySlang validation.
    (path.parent / "sources.yaml").write_text(
        "filesets: {rtl: {add: [.]}}\ntargets: {default: {filesets: [rtl]}}\n"
    )
    source_list(
        catalog,
        recipe,
        config=VectraConfig.model_validate(
            {
                "ordering": "none",
                "reports": {"directory": tmp_path, "single_unit": True},
            }
        ),
    )
    unit = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert unit["status"] == "prepared"
    assert unit["rollup"]["errors"] == 0
    assert unit["unused_analysis"] == {"status": "skipped", "reason": "no_top"}
    assert unit["timings_ms"] == {}
    assert unit["narrowing"] == {"status": "skipped", "attempts": []}
    assert unit["package_detection"] == "literal"
    assert unit["package_moves"] == []


def test_multiple_benches_have_separate_reports(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("demo.benches/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
            "targets: {sim: {filesets: [rtl], tops: [first_tb, second_tb]}}\n",
            "first_tb.sv": "module first_tb; endmodule\n",
            "second_tb.sv": "module second_tb; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, RtlRecipe)
    config = VectraConfig.model_validate(
        {
            "ordering": "none",
            "reports": {"directory": tmp_path, "single_unit": True},
        }
    )
    result = resolve_benches(catalog, recipe, config=config)
    assert set(result) == {"first_tb", "second_tb"}
    ids = set()
    for name in result:
        folder = tmp_path / f"tb-{name}"
        unit = yaml.safe_load((folder / "single-unit.yaml").read_text())
        assert unit["status"] == "prepared"
        ids.add(unit["run_id"])
        assert unit["tops"] == [name]
        assert not (folder / "compile-inputs.yaml").exists()
    assert len(ids) == 1
    resolve_benches(catalog, recipe, config=config)
    updated = yaml.safe_load((tmp_path / "tb-first_tb/single-unit.yaml").read_text())
    assert updated["run_id"] not in ids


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
reports: {compile_inputs: true}
""")
    app = typer.Typer()

    @app.callback()
    def configure(settings: ConfigOption = None, output: LogFileOption = None) -> None:
        pass

    @app.command()
    def elaborate(ctx: typer.Context) -> None:
        config = vectra_config(ctx)
        assert config.model_extra == {"my_flow": {"vendor": "custom"}}
        source_list(
            catalog,
            recipe,
            target="explicit",
            context=BuildContext(eda_vendor=config.model_extra["my_flow"]["vendor"]),
            config=config,
        )
        typer.echo("ok")

    args = ["--config", "vectra.yaml", "--log-file", "explicit.log"] if override else []
    result = CliRunner().invoke(app, [*args, "elaborate"])
    assert result.exit_code == 0, (result.exception, result.output)
    assert result.stdout == "ok\n"
    assert "file://" not in result.stderr
    assert result.stderr.count("RTL resolution:") == 1
    assert Path("configured.log").exists() is not override
    assert Path("explicit.log" if override else "configured.log").read_text() == result.stderr
    assert yaml.safe_load(Path(".vectra/reports/compile-inputs.yaml").read_text())["context"] == {
        "eda_vendor": "custom"
    }


def test_dependency_report_uses_workspace_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    dependency = tmp_path / "dependency"
    write_rtl_recipe(
        dependency,
        Ref("demo.lib/1.0"),
        '    options = {"width": [8, 16]}\n    default_options = {"width": 8}\n',
    )
    path = write_rtl_recipe(
        root,
        Ref("demo.root/1.0"),
        '    requires_packages = ("demo.lib/1.0",)\n'
        '    default_options = {"demo.lib/*:width": 16}\n',
    )
    for folder in (root, dependency):
        write_files(
            folder,
            {
                "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
                "targets: {default: {filesets: [rtl]}}\n",
                "unit.sv": f"module {folder.name}; endmodule\n",
            },
        )
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    workspace.add(dependency)
    monkeypatch.chdir(workspace.path.parent)
    recipe = locked_recipe(catalog, path)
    config = VectraConfig.model_validate(
        {"reports": {"dependency_tree": True, "single_unit": True}}
    )
    with trace_operations() as trace:
        source_list(catalog, recipe, config=config)
    assert trace.installs == trace.package_downloads == 0
    tree = yaml.safe_load(Path(".vectra/reports/dependency-tree.yaml").read_text())
    packages = tree["packages"]
    assert packages[tree["root"]]["dependencies"] == ["demo.lib/1.0"]
    assert packages["demo.lib/1.0"] == {"options": {"width": "16"}, "dependencies": []}
    unit = yaml.safe_load(Path(".vectra/reports/single-unit.yaml").read_text())
    assert unit["source_groups"] == [
        {
            "component": ref,
            "target": "default",
            "fileset": "rtl",
            "add": ["."],
            "files": [str(folder / "unit.sv")],
        }
        for ref, folder in (("demo.lib/1.0", dependency), ("demo.root/1.0", root))
    ]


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
    source_list(catalog, recipe, config=VectraConfig(log_file=log))
    assert "changes active syntax" in capsys.readouterr().err
    assert "changes active syntax" in log.read_text()
    assert not logger.handlers


def test_single_unit_reports_group_boundaries_and_pre_narrowing_positions(tmp_path: Path) -> None:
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
    config = VectraConfig.model_validate(
        {
            "tool_cwd": None,
            "narrow": True,
            "reports": {"single_unit": True, "directory": tmp_path},
        }
    )
    source_list(catalog, locked_recipe(catalog, path), target="synth", config=config)
    unit = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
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
    assert unit["output_files"][0] == str(root / "rtl/b_base.sv")
    assert unit["incdir_usage"] == {
        str(root / "inc"): "include",
        str(root / "inc/sub"): "local_or_skipped",
        str(root / "shadow"): "local_or_skipped",
    }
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
    config.write_text(
        f"reports: {{directory: {tmp_path}, single_unit: true, compile_inputs: true}}\n"
    )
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

    add_check_single_unit_command(app, catalog_factory=lambda _: catalog)
    args = ["--config", str(config), "check-single-unit", "--recipe", str(recipe)]
    report = tmp_path / "single-unit.yaml"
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
    _check_failed_reports(tmp_path, unit["run_id"])


def _check_failed_reports(directory: Path, previous_id: str) -> None:
    unit = yaml.safe_load((directory / "single-unit.yaml").read_text())
    inputs = yaml.safe_load((directory / "compile-inputs.yaml").read_text())
    assert unit["run_id"] == inputs["run_id"] != previous_id
    assert unit["started_at"] == inputs["started_at"]
    assert unit["generated_at"] and inputs["generated_at"]
    assert unit["status"] == inputs["status"] == "failed"
    assert "pp.sv" in unit["order_errors"][0]["message"]
    assert unit["rollup"]["errors"] == 1
    assert "pp.sv" in inputs["diagnostics"][0]


def test_compilation_mode_survives_package_moves_and_narrowing(tmp_path: Path) -> None:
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
    assert "missing_cell" in str(validate_single_unit(shared).diagnostics)
    settings = tmp_path / "vectra.yaml"
    settings.write_text(
        "single_unit: false\nordering: packages\nnarrow: true\n"
        f"reports: {{directory: {tmp_path}, compile_inputs: true, single_unit: true}}\n"
    )
    separate = source_list(catalog, recipe, config=VectraConfig.load(settings))
    assert not separate.single_unit
    assert [file.name for file in separate.files] == ["words.sv", "defs.sv", "top.sv"]
    assert not validate_single_unit(separate).diagnostics
    assert yaml.safe_load((tmp_path / "compile-inputs.yaml").read_text())["single_unit"] is False
    report = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert report["options"] == {
        "ordering": "packages",
        "narrow": True,
        "single_unit": False,
        "pyslang_warnings": False,
    }
    assert report["rollup"]["errors"] == 0
    assert report["unused_analysis"]["status"] == "completed"


def test_reduction_error_diff_has_bounded_examples(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(tmp_path / "project", Ref("demo.diff/1.0"))
    write_files(
        path.parent,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top]}}\n",
            "top.sv": "module top; endmodule\n",
            "broken.sv": "module unused; int a = ; int b = ; endmodule\n",
        },
    )
    config = VectraConfig.model_validate(
        {
            "narrow": True,
            "reports": {"single_unit": True, "directory": tmp_path},
            "diagnostics": {"max_items": 1},
        }
    )
    inputs = source_list(catalog, locked_recipe(catalog, path), config=config)
    assert len(inputs.files) == 2
    report = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert report["narrowing"]["status"] == "rolled_back"
    assert report["narrowing"]["attempts"][0]["reason"] == report["reduction_fallback"]
    assert "changed PySlang errors" in report["reduction_fallback"]
    (diff,) = report["reduction_error_diffs"]
    assert diff["added"] == {"total": 0, "examples": []}
    assert diff["removed"]["total"] == 2
    (example,) = diff["removed"]["examples"]
    assert example["file"] == str(path.parent / "broken.sv")
    assert example["code"] == "ExpectedExpression"
    assert example["component"] == "demo.diff/1.0"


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
    config = VectraConfig.model_validate(
        {
            "log_level": "quiet",
            "reports": {"single_unit": True, "directory": tmp_path},
        }
    )
    source_list(catalog, locked_recipe(catalog, path), config=config)
    report = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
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
    recipe = locked_recipe(catalog, path)
    reports = []
    for level in ("warning", "debug"):
        config = VectraConfig.model_validate(
            {
                "log_level": level,
                "diagnostics": {"max_items": 1, "pyslang_warnings": True},
                "reports": {"single_unit": True, "directory": tmp_path},
            }
        )
        source_list(catalog, recipe, config=config)
        reports.append(yaml.safe_load((tmp_path / "single-unit.yaml").read_text()))
    limited, full = reports
    assert limited["rollup"] == full["rollup"]
    assert limited["order_errors"] == full["order_errors"]
    assert len(limited["order_errors"]) >= 2
    for key in ("includes", "package_moves", "order_warnings", "design_warnings"):
        assert len(full[key]) > 1, key
        assert limited[key] == full[key][:1]
        assert limited[f"{key}_omitted"] == len(full[key]) - 1
        assert full[f"{key}_omitted"] == 0


@pytest.mark.parametrize("enabled", [False, True])
def test_preprocessor_warnings_follow_the_same_switch_without_a_top(
    tmp_path: Path, *, enabled: bool
) -> None:
    root = tmp_path / "lib"
    path = write_rtl_recipe(root, Ref("ip.lib/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: [defs.svh, lib.sv]}}\n"
            "targets: {default: {filesets: [rtl]}}\n",
            "defs.svh": "`define FOO 0\n`define FOO 1\n",
            "lib.sv": "`BAD_DIRECTIVE\nmodule lib; endmodule\n",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    config = VectraConfig.model_validate(
        {
            "diagnostics": {"pyslang_warnings": enabled},
            "reports": {"single_unit": True, "directory": tmp_path},
        }
    )
    source_list(catalog, locked_recipe(catalog, path), config=config)
    report = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert [issue["code"] for issue in report["order_errors"]] == ["UnknownDirective"]
    warnings = [issue["code"] for issue in report["order_warnings"]]
    assert warnings == (["RedefiningMacro"] if enabled else [])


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

    add_check_single_unit_command(app, catalog_factory=lambda _: catalog)
    cfg = tmp_path / "vectra.yaml"
    return app, ["--config", str(cfg), "check-single-unit", "--recipe", str(path)]


@pytest.mark.parametrize("level", ["warning", "debug"])
def test_compiler_warnings_are_opt_in_even_with_debug_logs(tmp_path: Path, level: str) -> None:
    app, args = _width_check(tmp_path)
    (tmp_path / "vectra.yaml").write_text(
        f"reports: {{single_unit: true, directory: {tmp_path}}}\nlog_level: {level}\n"
    )
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0 and "truncates" not in result.stderr
    assert "Summary  errors=0  warnings=0" in result.stderr
    unit = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert unit["rollup"]["warnings"] == 0
    assert "design_warnings" not in unit and "design_warnings_omitted" not in unit


def test_design_warning_display_is_bounded_but_totals_are_complete(tmp_path: Path) -> None:
    app, args = _width_check(tmp_path)
    cfg = tmp_path / "vectra.yaml"
    config = (
        f"reports: {{single_unit: true, directory: {tmp_path}}}\n"
        "diagnostics: {max_items: 1, pyslang_warnings: true}\n"
    )
    cfg.write_text(config)
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0 and "truncates" not in result.stderr
    assert "Summary  errors=0  warnings=2" in result.stderr
    unit = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert unit["rollup"]["warnings"] == 2
    assert unit["design_warnings_omitted"] == len(unit["design_warnings"]) == 1
    assert unit["unused_analysis"]["status"] == "completed" and not unit["unused_files"]
    cfg.write_text(config + "log_level: debug\n")
    debug = CliRunner().invoke(app, args)
    assert debug.exit_code == 0 and "truncates" in debug.stderr
    full = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert full["rollup"] == unit["rollup"]
    assert full["design_warnings_omitted"] == 0
    assert len(full["design_warnings"]) == 2
