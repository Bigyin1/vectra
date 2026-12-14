"""CLI feedback under partial failures, retries and repeated diagnostics."""

import base64
from pathlib import Path

import pytest
import typer
import yaml  # type: ignore[import-untyped]
from conan.api.output import ConanOutput  # type: ignore[import-untyped]
from typer.testing import CliRunner, Result

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra._internal.client.output import conan_output
from vectra.api.catalog import Catalog
from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Ref
from vectra.api.rtl import testbench_sources as benches
from vectra.testing.configuration import configured_home
from vectra.tools.cli import (
    ConfigOption,
    LogFileOption,
    LogLevelOption,
    add_check_single_unit_command,
    add_compile_inputs_command,
)


def _invoke(
    root: Path,
    rtl: str,
    *,
    command: str = "check-single-unit",
    settings: str = "",
    filesets: dict[str, object] | None = None,
) -> Result:
    catalog = Catalog(configured_home(root / "conan"))
    recipe = write_rtl_recipe(root / "project", Ref("demo.feedback/1.0"))
    filesets = filesets or {"rtl": {"add": ["."]}}
    write_files(
        recipe.parent,
        {
            "sources.yaml": yaml.safe_dump(
                {
                    "filesets": filesets,
                    "targets": {"default": {"filesets": list(filesets), "tops": ["top"]}},
                }
            ),
            "top.sv": rtl,
        },
    )
    locked_recipe(catalog, recipe)
    cfg = root / "vectra.yaml"
    cfg.write_text(
        f"reports: {{single_unit: true, compile_inputs: true, directory: {root}/reports}}\n"
        + settings
    )
    app = typer.Typer()

    @app.callback()
    def configure(config: ConfigOption = None) -> None:
        pass

    add_check_single_unit_command(app, catalog_factory=lambda _: catalog)
    add_compile_inputs_command(app, catalog_factory=lambda _: catalog)
    return CliRunner().invoke(app, ["--config", str(cfg), command, "--recipe", str(recipe)])


@pytest.mark.parametrize("valid", [True, False])
def test_unwritable_report_preserves_the_check_result(tmp_path: Path, *, valid: bool) -> None:
    reports = tmp_path / "reports"
    (reports / "single-unit.yaml").mkdir(parents=True)
    rtl = "module top; endmodule\n" if valid else "module top; missing u(); endmodule\n"
    result = _invoke(tmp_path, rtl, settings="log_level: quiet\n")
    assert result.exit_code == 1
    assert "Cannot write RTL report" in result.stderr and "single-unit.yaml" in result.stderr
    assert ("compilation failed" in result.stderr) is not valid
    assert ("UnknownModule" in result.stderr) is not valid
    assert ("compilation passed" in result.stdout) is valid
    assert (reports / "compile-inputs.yaml").is_file()


def test_compile_inputs_reports_a_failed_write_once(tmp_path: Path) -> None:
    (tmp_path / "reports/compile-inputs.yaml").mkdir(parents=True)
    result = _invoke(tmp_path, "module top; endmodule\n", command="compile-inputs")
    assert result.exit_code == 1
    assert result.stderr.count("Cannot write RTL report") == 1
    assert "compilation failed" not in result.stderr
    assert (
        yaml.safe_load((tmp_path / "reports/single-unit.yaml").read_text())["status"] == "prepared"
    )


def test_unwritable_directory_preserves_resolution_error(tmp_path: Path) -> None:
    (tmp_path / "reports").write_text("blocked")
    result = _invoke(tmp_path, "module top; endmodule\n", filesets={"rtl": {"add": ["missing.sv"]}})
    assert "Missing source path" in result.stderr and "missing.sv" in result.stderr
    assert result.exit_code == 1
    assert "Cannot write RTL report" in result.stderr


def test_error_limit_counts_distinct_causes(tmp_path: Path) -> None:
    result = _invoke(
        tmp_path,
        "module top; missing a(); missing b(); missing c(); missing d(); int x=bad; endmodule\n",
        settings="diagnostics: {max_errors: 2}\n",
    )
    assert result.exit_code == 1
    assert "UnknownModule x 4" in result.stderr
    assert "UndeclaredIdentifier" in result.stderr
    assert "Summary  errors=5" in result.stderr
    assert "more error group" not in result.stderr


def test_status_describes_retry_and_final_tool_inputs(tmp_path: Path) -> None:
    write_files(
        tmp_path / "project",
        {
            "broken.sv": "module broken; int a = ; endmodule\n",
            "spare.sv": "module spare; endmodule\n",
        },
    )
    result = _invoke(
        tmp_path,
        "module top; endmodule\n",
        command="compile-inputs",
        settings="log_level: status\nnarrow: true\n",
    )
    assert result.exit_code == 0, result.stderr
    assert len(yaml.safe_load(result.stdout)["files"]) == 2
    assert "workspace=0, packaged=0" in result.stderr
    assert "Ordering packages" in result.stderr
    assert "Retrying with independent" in result.stderr
    assert "files=3 -> 2, incdirs=0 -> 0, vlibs=0 -> 0" in result.stderr
    assert "RTL inputs prepared in" in result.stderr
    unit = yaml.safe_load((tmp_path / "reports/single-unit.yaml").read_text())
    assert unit["narrowing"]["status"] == "accepted"
    assert unit["narrowing"]["partial"] is True
    first, second = unit["narrowing"]["attempts"]
    assert first["mode"] == "full" and first["candidate_files"] == 2
    assert not first["accepted"] and "changed PySlang errors" in first["reason"]
    assert unit["reduction_error_diffs"][0]["attempt"] == 1
    assert second["mode"] == "independent_files" and second["accepted"]
    assert second["elapsed_ms"] >= 0 and second["candidate_files"] == 1
    assert unit["reduction_fallback"] is None


@pytest.mark.parametrize("include_directory", [True, False])
def test_category_history_preserves_partial_success_after_rejected_library(
    tmp_path: Path, *, include_directory: bool
) -> None:
    project = tmp_path / "project"
    write_files(
        project,
        {
            "broken.sv": "module broken; int a = ; endmodule\n",
            "spare.sv": "module spare; endmodule\n",
            "broken_lib.v": "module broken_lib; wire x = ; endmodule\n",
            "inc/spare.vh": "`define SPARE\n",
        },
    )
    fileset = {"add": ["*.sv"], "vlibs": ["broken_lib.v"]}
    if include_directory:
        fileset["incdirs"] = ["inc"]
    result = _invoke(
        tmp_path,
        "module top; endmodule\n",
        command="compile-inputs",
        filesets={"rtl": fileset},
        settings="narrow: true\n",
    )
    assert result.exit_code == 0, result.stderr
    unit = yaml.safe_load((tmp_path / "reports/single-unit.yaml").read_text())
    narrowing = unit["narrowing"]
    assert narrowing["status"] == "accepted" and narrowing["partial"]
    assert unit["reduction_fallback"] is None
    attempts = [(a["mode"], a["accepted"]) for a in narrowing["attempts"]]
    expected = [("full", False), ("files", False), ("independent_files", True), ("vlibs", False)]
    if include_directory:
        expected.append(("incdirs", True))
    assert attempts == expected
    assert [item["attempt"] for item in unit["reduction_error_diffs"]] == [1, 2, 4]
    assert unit["removed_files"] == [str(project / "spare.sv")]
    assert unit["removed_incdirs"] == ([str(project / "inc")] if include_directory else [])
    assert unit["removed_vlibs"] == []
    assert unit["rollup"]["errors"] == 2


@pytest.mark.parametrize("single_unit", [False, True])
def test_remaining_bench_reports_replace_previous_success(
    tmp_path: Path, *, single_unit: bool
) -> None:
    catalog = Catalog(configured_home(tmp_path / "home"))
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("demo.benches/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
            "targets: {sim: {filesets: [rtl], tops: [first, second, third]}}\n",
            "first.sv": "module first; endmodule\n",
            "rest.sv": "module second; endmodule\nmodule third; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, RtlRecipe)
    config = VectraConfig.model_validate(
        {
            "reports": {
                "directory": tmp_path,
                "single_unit": single_unit,
                "compile_inputs": True,
                "dependency_tree": True,
            }
        }
    )
    assert len(benches(catalog, recipe, config=config)) == 3
    (root / "rest.sv").unlink()
    with pytest.raises(InvalidPackage, match="'second', 'third'") as original:
        benches(catalog, recipe)
    with pytest.raises(InvalidPackage) as reported:
        benches(catalog, recipe, config=config)
    assert str(original.value) == str(reported.value)
    filename = "single-unit.yaml" if single_unit else "compile-inputs.yaml"
    first, second, third = (
        yaml.safe_load((tmp_path / f"tb-{name}" / filename).read_text())
        for name in ("first", "second", "third")
    )
    assert first["tops"] == ["first"]
    if single_unit:
        assert first["status"] == "prepared"
    assert second["status"] == "failed"
    assert first["run_id"] == second["run_id"] == third["run_id"]
    assert third["status"] == "skipped" and third["failed_top"] == "second"
    for filename in ("compile-inputs.yaml", "dependency-tree.yaml"):
        skipped = yaml.safe_load((tmp_path / "tb-third" / filename).read_text())
        assert skipped["status"] == "skipped" and skipped["run_id"] == first["run_id"]


@pytest.mark.parametrize("level", ["quiet", "warning", "status", "debug"])
def test_conan_url_redaction_in_console_and_log(tmp_path: Path, level: str) -> None:
    app = typer.Typer()

    @app.callback()
    def configure(log: LogFileOption = None, verbosity: LogLevelOption = None) -> None:
        pass

    @app.command()
    def probe() -> None:
        with conan_output():
            ConanOutput().warning("Warning https://user:example-secret@example.test/conan")
            ConanOutput().error("Failed https://user:example-secret@example.test/conan")

    log = tmp_path / "vectra.log"
    result = CliRunner().invoke(app, ["--log-level", level, "--log-file", str(log), "probe"])
    assert result.exit_code == 0
    assert "Failed https://***@example.test/conan" in result.stderr
    assert "example-secret" not in result.stderr
    assert log.read_text() == result.stderr


@pytest.mark.parametrize("kind", ["blackbox", "encrypted"])
def test_model_globs_match_only_unknown_module_names(tmp_path: Path, kind: str) -> None:
    root = tmp_path / "project"
    write_files(
        root,
        {
            "ram.v": "invalid model body",
            "lib/rom_A.v": "invalid model body",
            "vendor.v": "invalid model body",
        },
    )
    result = _invoke(
        tmp_path,
        "module top; sram_16x8 a(); rom_A b(); cell3 c(); fixed d(); "
        "SRAM_16x8 e(); rom_AB f(); cell9 g(); not_fixed h(); endmodule\n",
        filesets={
            "rtl": {"add": ["top.sv"]},
            "mem": {
                kind: True,
                "modules": ["sram_*", "rom_?", "cell[1-4]", "fixed"],
                "add": ["ram.v"],
                "vlibs": ["lib", "vendor.v"],
            },
        },
    )
    assert result.exit_code == 1
    report = yaml.safe_load((tmp_path / "reports/single-unit.yaml").read_text())
    inputs = yaml.safe_load((tmp_path / "reports/compile-inputs.yaml").read_text())
    assert report["suppressed_modules"] == dict.fromkeys(
        ["sram_16x8", "rom_A", "cell3", "fixed"], "blackbox"
    )
    assert not report["design_errors"]
    errors = report["order_errors"]
    assert len(errors) == 4
    for name in ("SRAM_16x8", "rom_AB", "cell9", "not_fixed"):
        assert any(f"unknown module '{name}'" in item["message"] for item in errors)
    assert report[f"{kind}_files"] == inputs[f"{kind}_files"] == [str(root / "ram.v")]
    assert report[f"{kind}_vlibs"] == inputs[f"{kind}_vlibs"] == inputs["vlibs"]
    assert inputs["vlibs"] == [str(root / "lib"), str(root / "vendor.v")]


@pytest.mark.parametrize("command", ["compile-inputs", "check-single-unit"])
def test_unused_blackbox_report(tmp_path: Path, command: str) -> None:
    root = tmp_path / "project"
    write_files(root, {"a.v": "invalid", "unused.v": "invalid", "cells/m.v": "invalid"})
    result = _invoke(
        tmp_path,
        "module top; ram_A a(); endmodule\n",
        command=command,
        filesets={
            "rtl": {"add": ["top.sv"]},
            "used": {"add": ["a.v"], "blackbox": True, "modules": ["ram_*"]},
            "unused": {
                "add": ["a.v", "unused.v"],
                "vlibs": ["cells"],
                "blackbox": True,
                "modules": ["other"],
            },
        },
        settings="narrow: true\n",
    )
    assert result.exit_code == 0, result.stderr
    report = yaml.safe_load((tmp_path / "reports/single-unit.yaml").read_text())
    assert report["unused_files"] == [str(root / "unused.v")]
    assert report["unused_vlibs"] == [str(root / "cells")]
    if command == "compile-inputs":
        assert report["narrowing"]["status"] == "accepted"
        assert report["narrowing"]["trimmed_models"]
        assert report["removed_files"] == report["unused_files"]
        assert report["removed_vlibs"] == report["unused_vlibs"]
        assert yaml.safe_load(result.stdout)["blackbox_files"] == [str(root / "a.v")]
    else:
        assert report["narrowing"]["status"] == "skipped"
        assert not report["removed_files"]


def test_encrypted_fileset_visible_in_tool_inputs_and_check_report(tmp_path: Path) -> None:
    write_files(
        tmp_path / "project",
        {"cells.v": "module bad; int a = ; endmodule\n", "bundle.v": "invalid"},
    )
    result = _invoke(
        tmp_path,
        "module top; vendor_cell m(); endmodule\n",
        filesets={
            "rtl": {"add": ["top.sv"]},
            "cells": {
                "encrypted": True,
                "modules": ["vendor_cell"],
                "add": ["cells.v"],
                "vlibs": ["bundle.v"],
            },
        },
        settings="log_level: status\n",
    )
    assert result.exit_code == 0, result.stderr
    assert "skipped by PySlang: encrypted files=1, libraries=1" in result.stderr
    report = yaml.safe_load((tmp_path / "reports/single-unit.yaml").read_text())
    inputs = yaml.safe_load((tmp_path / "reports/compile-inputs.yaml").read_text())
    assert report["suppressed_modules"] == {"vendor_cell": "blackbox"}
    assert report["encrypted_vlibs"] == inputs["encrypted_vlibs"] == inputs["vlibs"]
    assert inputs["vlibs"] == [str(tmp_path / "project/bundle.v")]
    assert (
        report["encrypted_files"]
        == inputs["encrypted_files"]
        == [str(tmp_path / "project/cells.v")]
    )


@pytest.mark.parametrize("command", ["compile-inputs", "check-single-unit"])
def test_base64_library_reports_one_limit_without_printing_data(
    tmp_path: Path, command: str
) -> None:
    encoded = base64.encodebytes(bytes(range(256)) * 32).decode("ascii")
    write_files(tmp_path / "project", {"vendor.v": encoded})
    result = _invoke(
        tmp_path,
        "module top; vendor u(); endmodule\n",
        filesets={"rtl": {"add": ["top.sv"], "vlibs": ["vendor.v"]}},
        command=command,
        settings="narrow: true\nlog_level: debug\n",
    )
    assert result.exit_code == int(command == "check-single-unit"), result.stderr
    assert "vendor.v" in result.stderr
    assert result.stderr.count("Possible encrypted model") == 1
    assert "Base64" in result.stderr and "encrypted: true" in result.stderr
    text = (tmp_path / "reports/single-unit.yaml").read_text()
    assert encoded[:48] not in result.stderr + text
    report = yaml.safe_load(text)
    assert report["unused_analysis"]["reason"] == "parse_error_limit"
    assert report["narrowing"]["status"] == "skipped"
    (issue,) = report["order_errors"]
    assert issue["code"] == "ParseErrorLimit"
    assert issue["file"].endswith("vendor.v")
    assert issue["component"] == "demo.feedback/1.0"
    assert issue["occurrences"] == report["rollup"]["errors"] >= 50
    assert "encrypted: true" in issue["hint"]
    inputs = yaml.safe_load((tmp_path / "reports/compile-inputs.yaml").read_text())
    assert inputs["vlibs"] == [str(tmp_path / "project/vendor.v")]
