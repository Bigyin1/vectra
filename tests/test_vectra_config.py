"""Flow-independent diagnostics and RTL reports through the public entry points."""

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
from vectra.api.errors import InvalidPackage, SingleUnitCheckError
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Ref
from vectra.api.rtl import BuildContext, source_list
from vectra.api.rtl import testbench_sources as resolve_benches
from vectra.api.workspace import Workspace
from vectra.testing.configuration import configured_home
from vectra.tools.cli import ConfigOption, LogFileOption, vectra_config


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
  rtl: {add: [rtl], vlibs: [lib]}
  models: {add: [models]}
targets:
  synth: {filesets: [rtl], tops: [top]}
""",
            "rtl/top.sv": "module top; import words::*; word_t value; cell_model m(); endmodule\n",
            "rtl/unused.sv": "module unused; endmodule\n",
            "rtl/words.sv": "package words; typedef int word_t; endpackage\n",
            "models/gate.sv": "module cell_model; endmodule\n",
            "lib/spare.sv": "module spare; endmodule\n",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    output = tmp_path / "reports"
    config = VectraConfig.model_validate(
        {
            "single_unit": {"narrow": True},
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
    assert tree["packages"][tree["root"]]["options"] == {"tracks": "7"}
    assert unit["status"] == "passed"
    assert unit["output_files"] == inputs["files"] == list(map(str, sources.files))
    assert unit["constraints"][0]["before"].endswith("words.sv")
    assert unit["suppressed_modules"]["cell_model"].endswith("/models")
    assert unit["removed_files"] == [str(root / "rtl/unused.sv")]
    assert unit["removed_vlibs"] == [str(root / "lib")]
    assert unit["retries"] == ["sorting SystemVerilog packages"]


def test_limits_only_shorten_displayed_errors(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("demo.errors/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top]}}\n",
            "top.sv": "module top; missing_one a(); missing_two b(); endmodule\n",
            "extra.sv": "module extra; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    log = tmp_path / "vectra.log"
    settings = VectraConfig.model_validate(
        {
            "log_file": log,
            "log_level": "debug",
            "diagnostics": {"max_items": 1, "max_errors": 1},
            "reports": {"directory": tmp_path, "single_unit": True, "compile_inputs": True},
        }
    )
    with pytest.raises(SingleUnitCheckError) as caught:
        source_list(catalog, recipe, config=settings)
    assert "(+1 more errors)" in str(caught.value)
    assert len(caught.value.diagnostics) == 2
    unit = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert unit["status"] == "failed"
    assert unit["diagnostics"] == list(caught.value.diagnostics)
    assert (
        unit["output_files"]
        == yaml.safe_load((tmp_path / "compile-inputs.yaml").read_text())["files"]
    )
    text = log.read_text()
    assert "(+1 more)" in text and "file://" in text
    with pytest.raises(SingleUnitCheckError, match="missing_two"):
        source_list(catalog, recipe)
    assert log.read_text() == text


def test_header_discovery_and_shared_budget(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = materialize("trial-limit", tmp_path / "chain", size=5)
    recipe = locked_recipe(catalog, path)

    def run(**options: object) -> None:
        settings = VectraConfig.model_validate(
            {
                "single_unit": {"ordering": "full", **options},
                "reports": {"directory": tmp_path, "single_unit": True, "compile_inputs": True},
            }
        )
        source_list(catalog, recipe, target="headers", config=settings)

    run(max_retries=5)
    unit = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert len(unit["added_headers"]) == len(unit["retries"]) == 5
    with pytest.raises(InvalidPackage, match="limit of 0 trials"):
        run(max_retries=0)
    assert yaml.safe_load((tmp_path / "compile-inputs.yaml").read_text())["status"] == "failed"
    with pytest.raises(SingleUnitCheckError, match="step_0"):
        run(discover_headers=False)


def test_literal_order_can_be_released_in_full_mode(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = materialize("scoped-port", tmp_path / "project")
    manifest = path.with_name("sources.yaml")
    manifest.write_text(
        manifest.read_text().replace("rtl/types_pkg.sv, rtl/top.sv", "rtl/top.sv, rtl/types_pkg.sv")
    )
    recipe = locked_recipe(catalog, path)
    with pytest.raises(InvalidPackage, match="explicit order"):
        source_list(
            catalog,
            recipe,
            target="explicit",
            config=VectraConfig.model_validate({"single_unit": {"ordering": "full"}}),
        )
    config = VectraConfig.model_validate(
        {"single_unit": {"ordering": "full", "respect_explicit_order": False}}
    )
    result = source_list(catalog, recipe, target="explicit", config=config)
    assert [path.name for path in result.files] == ["types_pkg.sv", "top.sv"]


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
        {"single_unit": False, "reports": {"directory": tmp_path, "single_unit": True}}
    )
    result = resolve_benches(catalog, recipe, config=config)
    assert set(result) == {"first_tb", "second_tb"}
    for name in result:
        folder = tmp_path / f"tb-{name}"
        unit = yaml.safe_load((folder / "single-unit.yaml").read_text())
        assert unit["status"] == "skipped"
        assert unit["tops"] == [name]
        assert not (folder / "compile-inputs.yaml").exists()


@pytest.mark.parametrize("override", [True, False])
def test_custom_flow_owns_context_and_cli_log_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, override: bool
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = materialize("scoped-port", tmp_path / "project")
    recipe = locked_recipe(catalog, path)
    monkeypatch.chdir(tmp_path)
    Path(".vectra.yaml").write_text("""\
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

    args = ["--config", ".vectra.yaml", "--log-file", "explicit.log"] if override else []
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
    config = VectraConfig.model_validate({"reports": {"dependency_tree": True}})
    with trace_operations() as trace:
        source_list(catalog, recipe, config=config)
    assert trace.installs == trace.package_downloads == 0
    tree = yaml.safe_load(Path(".vectra/reports/dependency-tree.yaml").read_text())
    packages = tree["packages"]
    assert packages[tree["root"]]["dependencies"] == ["demo.lib/1.0"]
    assert packages["demo.lib/1.0"] == {"options": {"width": "16"}, "dependencies": []}
