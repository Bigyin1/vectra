"""CLI feedback under partial failures, retries and repeated diagnostics."""

import base64
from pathlib import Path

import pytest
import typer
import yaml  # type: ignore[import-untyped]
from conan.api.output import ConanOutput  # type: ignore[import-untyped]
from rich.text import Text
from typer.testing import CliRunner, Result

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra._internal.conan.output import conan_output
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError
from vectra.api.records import Ref
from vectra.testing.configuration import configured_home
from vectra.tools.cli import (
    ConfigOption,
    LogFileOption,
    LogLevelOption,
    add_slang_command,
)


def _invoke(
    root: Path,
    rtl: str,
    *,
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
    cfg.write_text(f"slang: {{report: {root}/reports/slang.yaml}}\n" + settings)
    app = typer.Typer()

    @app.callback()
    def configure(config: ConfigOption = None) -> None:
        pass

    add_slang_command(app, catalog_factory=lambda _: catalog)
    return CliRunner().invoke(app, ["--config", str(cfg), "slang", "--recipe", str(recipe)])


@pytest.mark.parametrize("valid", [True, False])
def test_unwritable_report_preserves_the_check_result(tmp_path: Path, *, valid: bool) -> None:
    reports = tmp_path / "reports"
    (reports / "slang.yaml").mkdir(parents=True)
    rtl = "module top; endmodule\n" if valid else "module top; missing u(); endmodule\n"
    result = _invoke(tmp_path, rtl, settings="logging:\n  level: quiet\n")
    assert result.exit_code == 1
    assert "Cannot write Slang report" in result.stderr and "slang.yaml" in result.stderr
    assert ("compilation failed" in result.stderr) is not valid
    assert ("UnknownModule" in result.stderr) is not valid
    assert ("compilation passed" in result.stdout) is valid


def test_unwritable_directory_preserves_resolution_error(tmp_path: Path) -> None:
    (tmp_path / "reports").write_text("blocked")
    result = _invoke(tmp_path, "module top; endmodule\n", filesets={"rtl": {"add": ["missing.sv"]}})
    assert "Missing source path" in result.stderr and "missing.sv" in result.stderr
    assert result.exit_code == 1
    assert "Cannot write Slang report" in result.stderr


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
    assert log.read_text() == Text.from_ansi(result.stderr).plain


def test_conan_colors_stay_in_terminal_only(tmp_path: Path) -> None:
    app = typer.Typer()

    @app.callback()
    def configure(log: LogFileOption = None) -> None:
        pass

    def unavailable(_: typer.Context) -> Catalog:
        with conan_output():
            ConanOutput(scope="conan").error("Failed to load the graph")
        raise CatalogError("\x1b[1;31mMissing profile\x1b[0m\nRun conan profile detect")

    add_slang_command(app, catalog_factory=unavailable)
    recipe = write_rtl_recipe(tmp_path / "project", Ref("demo.feedback/1.0"))
    log = tmp_path / "vectra.log"
    report = tmp_path / "slang.yaml"
    result = CliRunner().invoke(
        app,
        ["--log-file", str(log), "slang", "--recipe", str(recipe), "-o", str(report)],
        env={"CLICOLOR_FORCE": "1"},
        color=True,
    )
    assert result.exit_code == 1
    assert "\x1b[" in result.stderr.splitlines()[0]
    assert "Failed to load the graph" in result.stderr
    saved = log.read_text()
    assert "\x1b" not in saved
    assert "conan: ERROR: Failed to load the graph\n" in saved
    assert "Missing profile" in saved and "Run conan profile detect" in saved
    data = yaml.safe_load(report.read_text())
    assert data["order_errors"][0]["message"] == "Missing profile\nRun conan profile detect"
    assert data["rollup"]["by_cause"][0]["message"] == data["order_errors"][0]["message"]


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
    report = yaml.safe_load((tmp_path / "reports/slang.yaml").read_text())
    assert report["suppressed_modules"] == dict.fromkeys(
        ["sram_16x8", "rom_A", "cell3", "fixed"], "blackbox"
    )
    assert not report["design_errors"]
    errors = report["order_errors"]
    assert len(errors) == 4
    for name in ("SRAM_16x8", "rom_AB", "cell9", "not_fixed"):
        assert any(f"unknown module '{name}'" in item["message"] for item in errors)
    assert report[f"{kind}_files"] == [str(root / "ram.v")]
    assert report[f"{kind}_vlibs"] == report["vlibs"]
    assert report["vlibs"] == [str(root / "lib"), str(root / "vendor.v")]


def test_blackbox_report_retains_all_selected_models(tmp_path: Path) -> None:
    root = tmp_path / "project"
    write_files(root, {"a.v": "invalid", "unused.v": "invalid", "cells/m.v": "invalid"})
    result = _invoke(
        tmp_path,
        "module top; ram_A a(); endmodule\n",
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
    )
    assert result.exit_code == 0, result.stderr
    report = yaml.safe_load((tmp_path / "reports/slang.yaml").read_text())
    assert report["blackbox_files"] == [str(root / "a.v"), str(root / "unused.v")]
    assert report["blackbox_vlibs"] == [str(root / "cells")]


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
        settings="logging:\n  level: status\n",
    )
    assert result.exit_code == 0, result.stderr
    assert " encrypted files=1, libraries=1" in result.stderr
    report = yaml.safe_load((tmp_path / "reports/slang.yaml").read_text())
    assert report["suppressed_modules"] == {"vendor_cell": "blackbox"}
    assert report["encrypted_vlibs"] == report["vlibs"]
    assert report["vlibs"] == [str(tmp_path / "project/bundle.v")]
    assert report["encrypted_files"] == [str(tmp_path / "project/cells.v")]


def test_base64_library_reports_one_limit_without_printing_data(tmp_path: Path) -> None:
    encoded = base64.encodebytes(bytes(range(256)) * 32).decode("ascii")
    write_files(tmp_path / "project", {"vendor.v": encoded})
    result = _invoke(
        tmp_path,
        "module top; vendor u(); endmodule\n",
        filesets={"rtl": {"add": ["top.sv"], "vlibs": ["vendor.v"]}},
        settings="logging:\n  level: debug\n",
    )
    assert result.exit_code == 1, result.stderr
    assert "vendor.v" in result.stderr
    assert result.stderr.count("Possible encrypted model") == 1
    assert "Base64" in result.stderr and "encrypted: true" in result.stderr
    text = (tmp_path / "reports/slang.yaml").read_text()
    assert encoded[:48] not in result.stderr + text
    report = yaml.safe_load(text)
    (issue,) = report["order_errors"]
    assert issue["code"] == "ParseErrorLimit"
    assert issue["file"].endswith("vendor.v")
    assert issue["component"] == "demo.feedback/1.0"
    assert issue["occurrences"] == report["rollup"]["errors"] >= 50
    assert "encrypted: true" in issue["hint"]
    assert report["vlibs"] == [str(tmp_path / "project/vendor.v")]
