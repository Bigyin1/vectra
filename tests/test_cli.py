"""Embeddable CLI commands use the SDK and native Conan registration."""

import json
import logging
import re
from enum import Enum
from pathlib import Path
from shlex import join
from typing import Annotated, cast

import pytest
import typer
import yaml  # type: ignore[import-untyped]
from conan.api.output import LEVEL_WARNING, ConanOutput  # type: ignore[import-untyped]
from typer.testing import CliRunner, Result
from vectra_rtl import BuildContext
from vectra_rtl.cli import ConfigOption, RtlTarget, RtlTop, add_slang_command, rtl_top_argument

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_git import git_commit, write_files
from tests.fixture_publication import export_recipe, publish
from tests.helpers import locked_recipe, rtl_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from vectra import get_logger, timed
from vectra._internal.publication import PackageInput
from vectra._internal.stages import StageLock
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError
from vectra.api.recipes import ComponentRecipe
from vectra.api.records import Record, Ref
from vectra.api.runtime import StageContext
from vectra.api.workspace import Workspace
from vectra.testing.configuration import configured_home
from vectra.tools.cli import (
    LogFileOption,
    LogLevelOption,
    RecipeOption,
    add_lock_command,
    add_stage_commands,
    add_tree_command,
    create_workspace_app,
)

runner = CliRunner()


@pytest.mark.parametrize("level", ["quiet", "warning", "status", "debug"])
def test_flow_can_use_the_public_logger(tmp_path: Path, level: str) -> None:
    app = typer.Typer()
    flow_logger = get_logger("sample_flow")
    assert flow_logger is not get_logger("another_flow")
    log = tmp_path / "vectra.log"

    @app.callback()
    def configure(_log_level: LogLevelOption = None, _log_file: LogFileOption = None) -> None:
        pass

    @app.command()
    def synth() -> None:
        with timed("Running synthesis"):
            flow_logger.debug("Selected synthesis inputs")
            typer.echo("netlist.v")

    result = runner.invoke(app, ["--log-file", str(log), "--log-level", level, "synth"])
    assert result.exit_code == 0, (result.output, result.exception)
    assert result.stdout == "netlist.v\n"
    if level in {"status", "debug"}:
        assert result.stderr.startswith("vectra: Running synthesis...\n")
        assert re.search(r"vectra: Running synthesis completed in \d+\.\d ms\n$", result.stderr)
    else:
        assert result.stderr == ""
    assert ("vectra: Selected synthesis inputs" in result.stderr) is (level == "debug")
    assert log.read_text(encoding="utf-8") == result.stderr


def test_flow_timer_reports_stopped_stage_and_preserves_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = get_logger("simulator")
    error = RuntimeError("simulator failed")
    with (
        caplog.at_level(logging.INFO, logger=logger.name),
        pytest.raises(RuntimeError) as raised,
        timed("Running Xcelium", logger=logger),
    ):
        raise error

    assert raised.value is error
    assert [record.name for record in caplog.records] == [logger.name, logger.name]
    assert caplog.messages[0] == "Running Xcelium..."
    assert re.fullmatch(r"Running Xcelium stopped in \d+\.\d ms", caplog.messages[1])


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ("single_unit: {sort_packages: true}\n", "single_unit"),
        ("sort_packages: packages\n", "sort_packages"),
        ("ordering: none\n", "ordering"),
        ("narrow: true\n", "narrow"),
        ("reports: {}\n", "reports"),
        ("timescale: null\n", "timescale"),
        ("diagnostics: {max_errors: 0}\n", "max_errors"),
        ("diagnostics: {max_items: false}\n", "max_items"),
        ("slang: {unknown: true}\n", "unknown"),
        ("slang: {local_only: 'false'}\n", "local_only"),
        ("log_level: debug\nlog_level: status\n", "duplicate key"),
        ("diagnostics: {unknown: true}\n", "unknown"),
        ("single_unit: 1\n", "single_unit"),
        ("my_flow: {}\nmy_flow: {}\n", "duplicate key"),
    ],
)
def test_flow_reports_invalid_vectra_configuration(
    tmp_path: Path, contents: str, message: str
) -> None:
    # Rich can wrap a long temporary path in the middle of the filename.
    app = typer.Typer(no_args_is_help=True, rich_markup_mode=None)

    @app.callback()
    def configure(_config: ConfigOption = None) -> None:
        pass

    @app.command()
    def lint() -> None:
        pytest.fail("The command ran with an invalid configuration")

    config = tmp_path / "settings.yaml"
    config.write_text(contents, encoding="utf-8")

    result = runner.invoke(app, ["--config", str(config), "lint"])

    assert result.exit_code == 2, result.output
    assert str(config) in result.stderr
    assert message in result.stderr


def unavailable_catalog() -> Catalog:
    raise CatalogError("Unavailable test catalog")


@pytest.mark.parametrize(
    ("flags", "target_name", "top"),
    [((), "sim", "design_tb"), (("-t", "synth"), "synth", "design")],
)
def test_flow_top_uses_the_selected_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    flags: tuple[str, ...],
    target_name: str,
    top: str,
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    recipe = project / "conanfile.py"
    recipe.touch()
    (project / "sources.yaml").write_text(
        """\
targets:
  synth: {tops: [design]}
  sim: {tops: [design_tb]}
""",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    app = typer.Typer(callback=lambda: None)

    @app.command()
    def run(
        top: RtlTop = None,
        *,
        definition: RecipeOption = Path("conanfile.py"),
        mode: RtlTarget = "sim",
    ) -> None:
        typer.echo(f"{mode}: {top} ({definition.name})")

    arguments = ("run", "--recipe", str(recipe), *flags)
    result = runner.invoke(app, [*arguments, top])
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == f"{target_name}: {top} (conanfile.py)"

    assert _complete(app, (*arguments, "des")) == [top]


def _complete(app: typer.Typer, arguments: tuple[str, ...]) -> list[str]:
    words = ("custom-flow", *arguments)
    completed = runner.invoke(
        app,
        [],
        prog_name=words[0],
        env={
            "_CUSTOM_FLOW_COMPLETE": "complete_bash",
            "COMP_WORDS": join(words),
            "COMP_CWORD": str(len(words) - 1),
        },
    )
    assert completed.exit_code == 0, completed.output
    return completed.stdout.split()


class _SimulationModel(str, Enum):
    BEHAVIORAL = "behavioral"
    GATE = "gate"


@pytest.mark.parametrize(
    ("default_model", "default_top"),
    [(None, "tb_default"), (_SimulationModel.BEHAVIORAL, "tb_behavioral")],
)
def test_flow_resolves_and_completes_tops_with_its_own_context(
    tmp_path: Path, default_model: _SimulationModel | None, default_top: str
) -> None:
    project = tmp_path / "project"
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = write_rtl_recipe(project, Ref("ip.top/1.0"))
    write_files(
        project,
        {
            "sources.yaml": """\
filesets:
  suites:
    discover_tops: true
    select:
      - context: simulation_model
        cases:
          default: {add: [tb_default.sv]}
          behavioral: {add: [tb_behavioral.sv]}
          gate: {add: [tb_gate.sv]}
targets:
  custom: {filesets: [suites]}
""",
            "tb_behavioral.sv": "module tb_behavioral; endmodule\n",
            "tb_default.sv": "module tb_default; endmodule\n",
            "tb_gate.sv": "module tb_gate; endmodule\n",
        },
    )
    locked_recipe(catalog, recipe)
    app = typer.Typer()

    @app.callback()
    def flow(
        model: Annotated[_SimulationModel | None, typer.Option("--model")] = default_model,
    ) -> None:
        pass

    def build_context(ctx: typer.Context) -> BuildContext:
        assert ctx.parent is not None
        model = cast(str | None, ctx.parent.params["model"])
        if model is None:
            return BuildContext()
        return BuildContext(simulation_model=_SimulationModel(model))

    @app.command()
    def run(
        top: Annotated[str | None, rtl_top_argument(build_context)] = None,
        *,
        definition: RecipeOption = Path("conanfile.py"),
        mode: RtlTarget = "custom",
    ) -> None:
        typer.echo(f"{definition}: {mode}, {top}")

    add_slang_command(app, catalog_factory=lambda _: catalog, context_factory=build_context)
    args = ("--recipe", str(recipe), "--target", "custom")
    check = ("--model", "gate", "slang", "-o", str(tmp_path / "slang.yaml"), *args)
    assert _complete(app, (*check, "tb_")) == ["tb_gate"]
    assert runner.invoke(app, (*check, "tb_gate")).exit_code == 0
    assert _complete(app, ("--model", "")) == ["behavioral", "gate"]
    assert _complete(app, ("run", *args, "tb_")) == [default_top]
    assert _complete(app, ("--model", "gate", "run", *args, "tb_")) == ["tb_gate"]


@pytest.mark.parametrize("enabled", [True, False])
def test_rtl_commands_agree_on_top_selection(tmp_path: Path, enabled: bool) -> None:
    project = tmp_path / "project"
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = write_rtl_recipe(project, Ref("ip.top/1.0"))
    write_files(
        project,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [wrapper.sv, top.sv], vlibs: [library]}
  testbench: {add: [tb_wrong.sv]}
targets:
  default: {filesets: [rtl]}
  sim: {filesets: [testbench]}
  broken: {filesets: [rtl], tops: [top, typo]}
  enabled: {filesets: [rtl], defines: [FEATURE], tops: [gated]}
""",
            "wrapper.sv": "module wrapper #(parameter int W = 0);\n"
            '  if (W == 0) begin : guard $error("bad default width"); end\nendmodule\n',
            "top.sv": "module top; wrapper #(.W(8)) child(); endmodule\n"
            "`ifdef FEATURE\nmodule gated; endmodule\n`endif\n",
            "library/model.v": "module model; endmodule\n",
            "tb_wrong.sv": "module actual_tb; endmodule\n",
        },
    )
    locked_recipe(catalog, recipe)
    config = project / "vectra.yaml"
    config.write_text(f"sort_packages: {enabled}\nslang: {{report: {tmp_path}/slang.yaml}}\n")
    app = typer.Typer()

    @app.callback()
    def configure(settings: ConfigOption = None) -> None:
        pass

    add_slang_command(app, catalog_factory=lambda _: catalog)

    def invoke(command: str, *args: str) -> Result:
        return runner.invoke(
            app, ["--config", str(config), command, "--recipe", str(recipe), *args]
        )

    no_top = invoke("slang")
    assert no_top.exit_code == 1
    assert "requires a top" in no_top.stderr and "sources.yaml" in no_top.stderr
    assert "bad default width" not in no_top.stderr

    for args, name in [
        (["typo"], "typo"),
        (["gated"], "gated"),
        (["model"], "model"),
        (["-t", "broken"], "typo"),
        (["-t", "sim"], "tb_wrong"),
    ]:
        result = invoke("slang", *args)
        assert result.exit_code == 1 and not result.stdout
        assert f"No RTL declarations for '{name}'" in result.stderr
        assert "bad default width" not in result.stderr
        assert "Design errors" not in result.stderr
    for args in (
        ["top"],
        ["-t", "enabled"],
        ["-t", "broken", "top"],
        ["-t", "sim", "actual_tb"],
    ):
        result = invoke("slang", *args)
        assert result.exit_code == 0, (result.output, result.exception)


@pytest.mark.parametrize(
    ("valid", "excluded"),
    [(True, False), (False, False), (True, True)],
    ids=("declared-order", "macro-after-use", "explicit-exclude"),
)
def test_flow_can_register_a_standalone_single_unit_check(
    tmp_path: Path, *, valid: bool, excluded: bool
) -> None:
    project = tmp_path / "project"
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = write_rtl_recipe(project, Ref("ip.top/1.0"))
    inputs = ["macros.sv", "top.sv"] if valid else ["top.sv", "macros.sv"]
    rtl = {"add": [*inputs, "unused.sv"], "incdirs": ["headers"]}
    if excluded:
        rtl["add"].append("omitted.sv")
        rtl["exclude"] = ["omitted.sv"]
    manifest = yaml.safe_dump(
        {
            "filesets": {"rtl": rtl, "models": {"add": ["omitted.sv"]}},
            "targets": {"default": {"filesets": ["rtl"], "tops": ["top"]}},
        }
    )
    write_files(
        project,
        {
            "sources.yaml": manifest,
            "macros.sv": "`define WIDTH 4\n",
            "top.sv": (
                "module top; logic [`WIDTH-1:0] data; intentionally_omitted model(); endmodule\n"
            ),
            "unused.sv": "module unused; endmodule\n",
            "omitted.sv": "module intentionally_omitted; endmodule\n",
            "headers/debug.vh": "`define DEBUG\n",
        },
    )
    locked_recipe(catalog, recipe)
    app = typer.Typer(callback=lambda: None)
    add_slang_command(app, catalog_factory=lambda _: catalog)
    result = runner.invoke(
        app,
        [
            "slang",
            "top",
            "--recipe",
            str(recipe),
            "-t",
            "default",
            "-o",
            str(tmp_path / "slang.yaml"),
        ],
    )
    if valid and not excluded:
        assert result.exit_code == 0, (result.stderr, result.exception)
        assert result.stdout.strip() == "Single-unit compilation passed"
    else:
        assert result.exit_code == 1, (result.stderr, result.exception)
        diagnostic = "unknown module 'intentionally_omitted'" if excluded else "WIDTH"
        assert diagnostic in result.stderr
        assert "Single-unit compilation failed" in result.stderr
        if not valid:
            assert "`WIDTH is defined later at" in result.stderr
            assert "macros.sv:1" in result.stderr
            assert f"place {project / 'macros.sv'} before {project / 'top.sv'}" in result.stderr
        assert result.stdout == ""


def test_help_and_invalid_arguments_do_not_initialize_conan(tmp_path: Path) -> None:
    app = typer.Typer()
    app.add_typer(create_workspace_app(catalog_factory=unavailable_catalog), name="workspace")
    add_slang_command(app, catalog_factory=lambda _: unavailable_catalog())
    add_lock_command(app, catalog_factory=lambda _: unavailable_catalog())
    add_tree_command(app, catalog_factory=lambda _: unavailable_catalog())

    @app.command()
    def simulate() -> None:
        typer.echo("simulation")

    assert runner.invoke(app, ["simulate"]).stdout == "simulation\n"
    assert runner.invoke(app, ["--help"]).exit_code == 0
    for command in ([], ["add"], ["open"], ["remove"], ["list"]):
        help_result = runner.invoke(app, ["workspace", *command, "--help"])
        assert help_result.exit_code == 0, help_result.output
    assert runner.invoke(app, ["workspace", "add"]).exit_code == 2
    result = runner.invoke(app, ["workspace", "list"])
    assert result.exit_code == 1
    assert "Error: Unavailable test catalog" in result.stderr
    assert "Traceback" not in result.output

    assert runner.invoke(app, ["slang", "--help"]).exit_code == 0
    assert runner.invoke(app, ["lock", "--help"]).exit_code == 0
    assert runner.invoke(app, ["tree", "--help"]).exit_code == 0
    assert runner.invoke(app, ["lock", str(tmp_path / "missing.py")]).exit_code == 2
    assert runner.invoke(app, ["slang", "--recipe", str(tmp_path / "missing.py")]).exit_code == 2
    recipe = tmp_path / "conanfile.py"
    recipe.touch()
    report = runner.invoke(
        app, ["slang", "--recipe", str(recipe), "-o", str(tmp_path / "slang.yaml")]
    )
    assert report.exit_code == 1
    assert "Unavailable test catalog" in report.stderr
    assert report.stdout == ""


def test_lock_command_refreshes_native_lockfile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    dependency = tmp_path / "library"
    write_files(
        dependency,
        {
            "conanfile.py": """\
from conan import ConanFile

class Library(ConanFile):
    name = 'ip.library'
    version = '1.0'
""",
        },
    )
    reference = export_recipe(catalog, dependency)
    project = tmp_path / "project"
    recipe = write_rtl_recipe(
        project, Ref("ip.top/1.0"), '    requires_packages = ("ip.library/1.0",)\n'
    )
    monkeypatch.chdir(project)
    app = typer.Typer(callback=lambda: None)
    add_lock_command(app, catalog_factory=lambda _: catalog)

    output = recipe.with_name("conan.lock")
    created = runner.invoke(app, ["lock"])
    assert created.exit_code == 0, created.output
    assert created.stdout.strip() == str(output)
    assert [entry.partition("%")[0] for entry in json.loads(output.read_text())["requires"]] == [
        reference
    ]

    write_rtl_recipe(project, Ref("ip.top/1.0"))
    refreshed = runner.invoke(app, ["lock", str(recipe)])
    assert refreshed.exit_code == 0, refreshed.output
    assert json.loads(output.read_text())["requires"] == []


def test_tree_shows_resolved_options_and_expands_shared_subtrees_once(
    catalog: Catalog, tmp_path: Path
) -> None:
    leaf = publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("demo-ip.leaf/v1"), primary=True))
    shared_path = write_rtl_recipe(
        tmp_path / "shared",
        Ref("demo-ip.shared/v1"),
        f"    requires_packages = ({str(leaf.ref)!r},)\n"
        "    track_sources = False\n"
        '    options = {"tracks": [7, 9], "layout": ["compact", "wide"]}\n'
        '    default_options = {"tracks": 7, "layout": "compact"}\n',
    )
    shared = catalog.context(locked_recipe(catalog, shared_path), expected=StageContext).publish()
    left, right = (
        publish(
            catalog,
            FIXTURE_RECIPE,
            PackageInput(Ref(f"demo-ip.{side}/v1"), primary=True),
            dependencies=(shared.ref,),
        )
        for side in ("left", "right")
    )
    requires = tuple(str(record.ref.without_revision()) for record in (right, left))
    path = write_rtl_recipe(
        tmp_path / "project",
        Ref("demo.root/1.0"),
        f"    requires_packages = {requires!r}\n"
        '    options = {"trace": [True, False]}\n'
        '    default_options = {"trace": False, "demo-ip.shared/*:tracks": 9}\n',
    )
    locked_recipe(catalog, path)
    app = typer.Typer(callback=lambda: None)
    add_tree_command(app, catalog_factory=lambda _: catalog)

    with trace_operations() as trace:
        result = runner.invoke(app, ["tree", "--recipe", str(path)])

    assert result.exit_code == 0, (result.output, result.exception)
    assert result.stdout.splitlines() == [
        "demo.root/1.0 [trace=False]",
        "├── demo-ip.left/v1",
        "│   └── demo-ip.shared/v1 [layout=compact, tracks=9]",
        "│       └── demo-ip.leaf/v1",
        "└── demo-ip.right/v1",
        "    └── demo-ip.shared/v1 [layout=compact, tracks=9] (*)",
    ]
    assert trace.installs == trace.package_downloads == trace.source_clones == 0


def test_workspace_selects_remote_with_an_explicit_home(tmp_path: Path) -> None:
    home = configured_home(tmp_path / "conan")
    catalog = Catalog(home)
    for name, port in (("first", 1), ("second", 2)):
        catalog._client.run("remote", "add", name, f"http://127.0.0.1:{port}")
    app = create_workspace_app(catalog_factory=unavailable_catalog)
    project = tmp_path / "project"
    args = ["--conan-home", str(home), "--remote", "second", "init", "--project-dir", str(project)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert (project / "conanws.yml").is_file()


def test_dotted_editable_names_are_quiet_during_workspace_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    package = tmp_path / "rtl"
    ref = Ref("demo.design/1.0")
    write_rtl_recipe(package, ref)
    project = tmp_path / "workspace"
    workspace = Workspace(catalog, project / "conanws.yml")
    workspace.add(package)
    monkeypatch.setattr(ConanOutput, "_conan_output_level", LEVEL_WARNING)
    monkeypatch.chdir(project)

    app = create_workspace_app(catalog_factory=lambda: catalog)
    result = runner.invoke(app, ["--log-level", "debug", "list"])
    assert result.exit_code == 0, result.output
    assert result.stdout == f"{ref}\t{package}\n"
    assert "Name containing special chars" not in result.stderr

    capsys.readouterr()
    assert catalog.get(ref, with_sources=True).is_editable
    assert "Name containing special chars" not in capsys.readouterr().err
    assert ConanOutput.get_output_level() == LEVEL_WARNING


def test_conan_output_settings_are_restored_after_a_failed_command(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    app = create_workspace_app(catalog_factory=lambda: catalog)
    (tmp_path / "conanws.yml").write_text("packages: [\n")
    original_level = ConanOutput.get_output_level()
    original_warning = ConanOutput.warning
    result = runner.invoke(app, ["--log-level", "debug", "list", "--project-dir", str(tmp_path)])
    assert result.exit_code == 1, result.output
    assert "Could not read the workspace" in result.stderr
    assert result.stdout == ""
    assert ConanOutput.get_output_level() == original_level
    assert ConanOutput.warning is original_warning


@pytest.mark.conan_remote
def test_cli_workspace_lifecycle_preserves_working_copy(
    catalog: Catalog, checkout: Path, git_origin: Path, tmp_path: Path
) -> None:
    assert git_origin.is_dir()
    path = checkout / "conanfile.py"
    git_commit(checkout, {path.name: rtl_recipe(Ref("soc.cpu/1.0"))}, push=True)
    record = catalog.context(
        locked_recipe(catalog, path, commit=True), expected=StageContext
    ).publish()
    app = typer.Typer()
    app.add_typer(create_workspace_app(catalog_factory=lambda: catalog), name="workspace")
    project = tmp_path / "project with spaces"
    destination = tmp_path / "local sources"
    options = ["--project-dir", str(project)]
    result = runner.invoke(app, ["workspace", "list", *options])
    assert result.exit_code == 0 and result.stdout == ""
    assert not project.exists()
    result = runner.invoke(
        app,
        ["workspace", "open", str(record.ref), *options, "--directory", str(destination)],
    )
    assert result.exit_code == 0, result.output
    source = destination
    assert str(source) in result.stdout
    (source / "cpu.sv").write_text("local work")
    result = runner.invoke(app, ["workspace", "add", str(source), *options])
    assert result.exit_code == 0, result.output
    result = runner.invoke(app, ["workspace", "list", *options])
    assert result.exit_code == 0 and result.stdout == f"{record.ref.without_revision()}\t{source}\n"
    result = runner.invoke(app, ["workspace", "remove", str(source), *options])
    assert result.exit_code == 0, result.output
    assert (source / "cpu.sv").read_text() == "local work"
    assert Workspace(catalog, project / "conanws.yml").members == {}
    result = runner.invoke(app, ["workspace", "remove", str(source), *options])
    assert result.exit_code == 1
    assert "Could not update the workspace" in result.stderr


def _publish_nested_recipes(catalog: Catalog, checkout: Path) -> tuple[Record, Record]:
    def stage(folder: str, result: str) -> Path:
        path = checkout / folder / "conanfile.py"
        path.parent.mkdir()
        path.write_text(
            "from vectra.api.recipes import PackageRecipe\n\n"
            "class Recipe(PackageRecipe):\n"
            f"    name = 'soc.cpu.be.{result}'\n"
            "    version = '1.0'\n"
            "    track_sources = True\n"
        )
        return path

    synth = stage("synth", "netlist")
    route = stage("route", "result")
    first, second = locked_recipe(catalog, synth), locked_recipe(catalog, route)
    git_commit(checkout, push=True)
    return first.publish(catalog), second.publish(catalog)


@pytest.mark.conan_remote
@pytest.mark.usefixtures("git_origin")
def test_cli_opens_two_nested_recipes_in_one_checkout(
    catalog: Catalog, checkout: Path, tmp_path: Path
) -> None:
    first, second = _publish_nested_recipes(catalog, checkout)

    project = tmp_path / "consumer"
    app = create_workspace_app(catalog_factory=lambda: catalog)
    opened = runner.invoke(app, ["open", str(first.ref), "--project-dir", str(project)])
    assert opened.exit_code == 0, opened.output
    synth = Path(opened.stdout.strip().splitlines()[-1])
    local_file = synth.parent / "cpu.sv"
    local_file.write_text("local edits")

    opened = runner.invoke(app, ["open", str(second.ref), "--project-dir", str(project)])
    assert opened.exit_code == 0, opened.output
    route = Path(opened.stdout.strip().splitlines()[-1])
    assert synth == route.parent / "synth"
    assert route.name == "route" and (route.parent / ".git").is_dir()
    assert local_file.read_text() == "local edits"
    assert Workspace(catalog, project / "conanws.yml").members == {
        first.ref.without_revision(): synth,
        second.ref.without_revision(): route,
    }
    installed = catalog.get(second.ref, with_sources=True)
    assert installed.source is not None
    assert (installed.source / "route/conanfile.py").is_file()


@pytest.mark.conan_remote
def test_cli_reports_invalid_ref_and_workspace_without_tracebacks(
    catalog: Catalog, tmp_path: Path
) -> None:
    app = create_workspace_app(catalog_factory=lambda: catalog)
    invalid = runner.invoke(app, ["open", "not-a-ref", "--project-dir", str(tmp_path)])
    assert invalid.exit_code == 1
    assert "Error:" in invalid.stderr
    assert not (tmp_path / "conanws.yml").exists()
    (tmp_path / "conanws.yml").write_text("packages: [\n")
    malformed = runner.invoke(app, ["list", "--project-dir", str(tmp_path)])
    assert malformed.exit_code == 1
    assert "workspace" in malformed.stderr
    assert "Traceback" not in malformed.output


@pytest.mark.conan_remote
def test_cli_adds_an_existing_package_with_a_recipe(catalog: Catalog, tmp_path: Path) -> None:
    package = tmp_path / "existing package"
    package.mkdir()
    recipe = write_rtl_recipe(package, Ref("soc.cpu/1.0"))
    (package / "cpu.sv").write_text("uncommitted local source")
    project = tmp_path / "consumer"
    app = create_workspace_app(catalog_factory=lambda: catalog)
    arguments = ["add", str(package), "--project-dir", str(project)]
    for _ in range(2):
        result = runner.invoke(app, arguments)
        assert result.exit_code == 0, result.output
        assert str(package) in result.stdout
    assert not (package / ".git").exists()
    assert (package / "cpu.sv").read_text() == "uncommitted local source"
    ref = Ref("soc.cpu/1.0")
    assert Workspace(catalog, project / "conanws.yml").members == {ref: package}
    result = runner.invoke(app, ["remove", str(package), "--project-dir", str(project)])
    assert result.exit_code == 0
    assert recipe.is_file()


@pytest.mark.conan_remote
def test_cli_rejects_a_package_without_a_recipe(
    catalog: Catalog,
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    package.mkdir()
    project = tmp_path / "consumer"
    app = create_workspace_app(catalog_factory=lambda: catalog)
    result = runner.invoke(app, ["add", str(package), "--project-dir", str(project)])
    assert result.exit_code == 1
    assert "Error:" in result.stderr and "Traceback" not in result.output
    assert not (project / "conanws.yml").exists()
    assert not (package / "conanfile.py").exists()


def _unit_check(tmp_path: Path, inputs: dict[str, str], *groups: list[str]) -> Result:
    root = tmp_path / "project"
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = write_rtl_recipe(root, Ref("ip.top/1.0"))
    filesets = {f"group{i}": {"add": entries, "incdirs": ["."]} for i, entries in enumerate(groups)}
    manifest = yaml.safe_dump(
        {
            "filesets": filesets,
            "targets": {"default": {"filesets": list(filesets), "tops": ["top"]}},
        }
    )
    write_files(root, {"sources.yaml": manifest, **inputs})
    locked_recipe(catalog, recipe)
    app = typer.Typer(callback=lambda: None)
    add_slang_command(app, catalog_factory=lambda _: catalog)
    return runner.invoke(
        app, ["slang", "--recipe", str(recipe), "-o", str(tmp_path / "slang.yaml")]
    )


@pytest.mark.parametrize("use", ["import words::*;", "words::word_t f;"])
def test_check_rejects_late_package_across_filesets(tmp_path: Path, use: str) -> None:
    result = _unit_check(
        tmp_path,
        {
            "top.sv": f"module top; {use} endmodule\n",
            "defs.svh": "package words; typedef int word_t; endpackage\n",
        },
        ["top.sv"],
        ["defs.svh"],
    )
    assert result.exit_code == 1, (result.output, result.exception)
    assert "File order and input errors" in result.stderr
    assert "package 'words' before its declaration" in result.stderr
    assert "top.sv:1" in result.stderr and "defs.svh:1" in result.stderr
    assert "sources.yaml" in result.stderr
    assert "Design errors" not in result.stderr


def test_check_groups_late_import_and_design_diagnostics(tmp_path: Path) -> None:
    result = _unit_check(
        tmp_path,
        {
            "top.sv": "module top; import words::*; logic [3:0] a; logic [7:0] b; assign a=b; "
            "int x = not_declared; endmodule\n",
            "defs.sv": "package words; endpackage\n",
        },
        ["top.sv"],
        ["defs.sv"],
    )
    assert result.exit_code == 1, (result.output, result.exception)
    assert "Design warnings" not in result.stderr and "truncates" not in result.stderr
    order, design = result.stderr.split("Design errors")
    assert "File order and input errors" in order and "before its declaration" in order
    assert "undeclared identifier 'not_declared'" in design


def test_check_preserves_package_move_warning_without_width_noise(tmp_path: Path) -> None:
    result = _unit_check(
        tmp_path,
        {
            "pre.svh": "`timescale 1ns/1ps\n",
            "a_top.sv": "`timescale 1ps/1ps\nmodule top; import words::*; "
            "logic [3:0] a; logic [7:0] b; assign a=b; endmodule\n",
            "z_words.sv": "package words; localparam time DELAY = 1ns; endpackage\n",
        },
        ["pre.svh"],
        ["*.sv"],
    )
    assert result.exit_code == 0, (result.output, result.exception)
    assert "Single-unit compilation passed" in result.stdout
    assert "File order and input warnings" in result.stderr
    assert "changed compiler settings for package words" in result.stderr
    assert "timescale from 1ps / 1ps to 1ns / 1ps" in result.stderr
    assert "Design warnings" not in result.stderr and "truncates" not in result.stderr


def test_check_explains_same_input_and_included_declarations(tmp_path: Path) -> None:
    result = _unit_check(
        tmp_path,
        {
            "top.sv": 'module top; import words::*; endmodule\n`include "defs.svh"\n',
            "defs.svh": "package words; endpackage\n",
        },
        ["top.sv"],
    )
    assert result.exit_code == 1, (result.output, result.exception)
    assert "Move the declaration or its include" in result.stderr
    assert "defs.svh:1" in result.stderr and "top.sv:1" in result.stderr


def test_check_lists_each_late_package_and_ignores_disabled_imports(tmp_path: Path) -> None:
    result = _unit_check(
        tmp_path,
        {
            "top.sv": "module top;\n`ifdef OFF\nimport spare::*;\n`endif\n"
            "import first::*; import second::*; first::word_t x; endmodule\n",
            "first.sv": "package first; typedef int word_t; endpackage\n",
            "second.sv": "package second; endpackage\n",
            "spare.sv": "package spare; endpackage\n",
        },
        ["top.sv"],
        ["*.sv"],
    )
    assert result.exit_code == 1, (result.output, result.exception)
    assert result.stderr.count("before its declaration") == 2
    assert "first.sv" in result.stderr and "second.sv" in result.stderr
    assert "spare.sv" not in result.stderr


def test_check_suggests_moving_the_input_that_includes_a_late_macro(tmp_path: Path) -> None:
    result = _unit_check(
        tmp_path,
        {
            "top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
            "wrapper.sv": '`include "defs.svh"\n',
            "defs.svh": "// sizes\n`define WIDTH 4\n",
        },
        ["top.sv", "wrapper.sv"],
    )
    assert result.exit_code == 1
    assert "`WIDTH is defined later at" in result.stderr
    assert "defs.svh:2" in result.stderr
    root = tmp_path / "project"
    assert f"place {root / 'wrapper.sv'} before {root / 'top.sv'}" in result.stderr


def test_check_suggests_a_local_edit_for_a_late_function_macro(tmp_path: Path) -> None:
    result = _unit_check(
        tmp_path,
        {
            "top.sv": "module top; int x = `INC(4); endmodule\n`define INC(n) ((n) + 1)\n",
        },
        ["top.sv"],
    )
    assert result.exit_code == 1
    assert "`INC is defined later at" in result.stderr and "top.sv:2" in result.stderr
    assert "Move the definition or its include before the use" in result.stderr
    assert "sources.yaml" not in result.stderr


def test_check_ignores_inactive_unselected_and_undefined_macros(tmp_path: Path) -> None:
    result = _unit_check(
        tmp_path,
        {
            "top.sv": "`define WIDTH 8\n`undef WIDTH\nmodule top; logic [`WIDTH:0] x; endmodule\n",
            "off.sv": "// `define WIDTH 9\n`ifdef OFF\n`define WIDTH 5\n`endif\n",
            "unselected.svh": "`define WIDTH 4\n",
        },
        ["top.sv", "off.sv"],
    )
    assert result.exit_code == 1
    assert "unknown macro" in result.stderr
    assert "defined later" not in result.stderr


def test_check_reports_first_late_definition_after_package_sort(tmp_path: Path) -> None:
    result = _unit_check(
        tmp_path,
        {
            "a_macro.sv": "`define WIDTH 3\n`undef WIDTH\n`define WIDTH 4\n",
            "top.sv": "module top; import words::*; endmodule\n",
            "words.sv": "package words; typedef logic [`WIDTH-1:0] word_t; endpackage\n",
        },
        ["*.sv"],
    )
    assert result.exit_code == 1
    assert "`WIDTH is defined later at" in result.stderr
    assert "earlier File Set" in result.stderr
    assert "a_macro.sv:1" in result.stderr and "a_macro.sv:3" not in result.stderr
    assert "words.sv" in result.stderr


def test_custom_bench_patterns_match_cli_and_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = write_rtl_recipe(tmp_path, Ref("ip.top/1.0"))
    write_files(
        tmp_path,
        {
            "sources.yaml": "testbench_patterns: ['*_test', 'CHECK??']\n"
            "filesets: {testbench: {add: [tb]}}\n"
            "targets: {sim: {filesets: [testbench]}, "
            "fixed: {filesets: [testbench], tops: [tb_a]}}\n",
            "tb/tb_a.sv": "module tb_a; endmodule\n",
            "tb/Bus_Test.sv": "module Bus_Test; endmodule\n",
            "tb/check01.v": "module check01; endmodule\n",
            "custom.yaml": "sort_packages: false\n",
        },
    )
    locked_recipe(catalog, recipe)
    app = typer.Typer()

    @app.callback()
    def configure(settings: ConfigOption = None) -> None:
        pass

    add_slang_command(app, catalog_factory=lambda _: catalog)
    command = ("slang", "-t", "sim")
    for args, expected in (
        (command, ["Bus_Test", "check01"]),
        (("--config", "custom.yaml", *command), ["Bus_Test", "check01"]),
        (("slang", "-t", "fixed"), ["tb_a"]),
    ):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        assert (
            sorted(yaml.safe_load(Path(".vectra/reports/slang.yaml").read_text())["tops"])
            == expected
        )
        assert _complete(app, (*args, "")) == expected


def test_flow_supplies_primary_without_an_rtl_recipe(catalog: Catalog, tmp_path: Path) -> None:
    app = typer.Typer()
    recipe = tmp_path / "conanfile.py"
    recipe.write_text(
        "from vectra.api.recipes import ComponentRecipe\n"
        "class Primary(ComponentRecipe):\n    name = 'docs'\n    version = '1.0'\n"
    )
    output = tmp_path / "components.lock"

    def primary(_ctx: typer.Context, selected: Catalog, path: Path) -> ComponentRecipe:
        assert selected is catalog
        assert path == recipe
        owner = locked_recipe(selected, path)
        assert isinstance(owner, ComponentRecipe)
        return owner

    add_stage_commands(app, recipe_factory=primary, catalog_factory=lambda _: catalog)
    result = runner.invoke(app, ["stage-lock", "--recipe", str(recipe)])
    assert result.exit_code == 0, result.output
    assert StageLock.load(output).components == {}
