"""Native Slang errors and Vectra CLI logging."""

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
from vectra._internal.errors import CatalogError
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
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
    cfg.write_text(settings)
    app = typer.Typer()

    @app.callback()
    def configure(config: ConfigOption = None) -> None:
        pass

    add_slang_command(app, catalog_factory=lambda _: catalog)
    return CliRunner().invoke(app, ["--config", str(cfg), "slang", "--recipe", str(recipe)])


def test_slang_uses_native_errors_and_writes_no_report(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    result = _invoke(tmp_path, "module top; absent a(); absent b(); endmodule\n")
    assert result.exit_code == 1
    errors = capfd.readouterr().err
    assert errors.count("unknown module 'absent'") == 2
    assert "top.sv:1:" in errors
    assert not (tmp_path / "reports").exists()
    assert "Summary" not in result.stderr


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
    result = CliRunner().invoke(
        app,
        ["--log-file", str(log), "slang", "--recipe", str(recipe)],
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


def test_blackbox_skips_files_libraries_and_search_paths(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    write_files(
        tmp_path / "project",
        {
            "vendor.v": "invalid model body",
            "lib/rom.v": "invalid model body",
            "ram.v": "invalid model body",
            "private/config.svh": "invalid model header",
            "public/config.svh": "`define WIDTH 4\n",
        },
    )
    filesets = {
        "models": {
            "blackbox": True,
            "add": ["vendor.v"],
            "vlibs": ["lib", "ram.v"],
            "incdirs": ["private"],
        },
        "rtl": {"add": ["top.sv"], "incdirs": ["public"]},
    }
    result = _invoke(
        tmp_path,
        '`include "config.svh"\nmodule top; logic [`WIDTH:0] a; rom u(); endmodule\n',
        filesets=filesets,
    )
    assert result.exit_code == 1
    errors = capfd.readouterr().err
    assert "unknown module 'rom'" in errors
    assert "invalid model" not in errors
    assert "config.svh:" not in errors
