"""Embeddable CLI commands use the SDK and native Conan registration."""

import json
import logging
from enum import Enum
from pathlib import Path
from shlex import join

import pytest
import typer
import yaml  # type: ignore[import-untyped]
from conan.api.output import LEVEL_WARNING, ConanOutput  # type: ignore[import-untyped]
from typer.testing import CliRunner, Result

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_git import git_commit, write_files
from tests.fixture_publication import export_recipe, publish
from tests.helpers import local_record, locked_recipe, release, rtl_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from vectra._internal.errors import CatalogError, InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Record, Ref
from vectra._internal.packages.workspace import Workspace
from vectra._internal.rtl.sources.manifest import SourcesManifest
from vectra.testing.configuration import configured_home
from vectra.tools.cli import (
    LogFileOption,
    LogLevelOption,
    RecipeOption,
    RtlTarget,
    RtlTop,
    add_lock_command,
    add_slang_command,
    add_tree_command,
    create_workspace_app,
)

runner = CliRunner()


@pytest.mark.parametrize("level", ["quiet", "warning", "status", "debug"])
def test_cli_applies_log_settings_to_child_loggers(tmp_path: Path, level: str) -> None:
    app = typer.Typer()
    flow_logger = logging.getLogger("vectra.sample_flow")
    log = tmp_path / "vectra.log"

    @app.callback()
    def configure(_log_level: LogLevelOption = None, _log_file: LogFileOption = None) -> None:
        pass

    @app.command()
    def synth() -> None:
        flow_logger.info("Running synthesis")
        flow_logger.debug("Selected synthesis inputs")
        typer.echo("netlist.v")

    result = runner.invoke(app, ["--log-file", str(log), "--log-level", level, "synth"])
    assert result.exit_code == 0, (result.output, result.exception)
    assert result.stdout == "netlist.v\n"
    if level in {"status", "debug"}:
        assert result.stderr.startswith("vectra: Running synthesis\n")
    else:
        assert result.stderr == ""
    assert ("vectra: Selected synthesis inputs" in result.stderr) is (level == "debug")
    assert log.read_text(encoding="utf-8") == result.stderr


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ("single_unit: true\n", "single_unit"),
        ("tool_cwd: .\n", "tool_cwd"),
        ("slang: {args: []}\n", "slang"),
        ("tools: {}\n", "tools"),
        ("targets: {sim: {single_unit: false}}\n", "single_unit"),
        ("targets: {sim: {tools: {vcs: []}}}\n", "vcs"),
        ("sort_packages: packages\n", "sort_packages"),
        ("log_level: debug\n", "log_level"),
        ("auto_incdirs: true\nauto_incdirs: false\n", "duplicate key"),
    ],
)
def test_invalid_manifest_settings(tmp_path: Path, contents: str, message: str) -> None:
    manifest = tmp_path / "sources.yaml"
    manifest.write_text(contents)
    with pytest.raises(InvalidPackage, match=message) as error:
        SourcesManifest.load(tmp_path)
    assert str(manifest) in str(error.value)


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
    assert _complete(app, ("run", "--recipe", str(recipe), "-t", "")) == ["sim", "synth"]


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


@pytest.mark.parametrize("command", [("rtl", "sources"), ("slang",), ("xcelium", "sim")])
def test_target_completion_only_lists_local_declarations(
    tmp_path: Path, command: tuple[str, ...]
) -> None:
    from vectra.tools.main import app

    recipe = tmp_path / "conanfile.py"
    recipe.touch()
    args = (*command, "--recipe", str(recipe))
    assert _complete(app, (*args, "-t", "")) == []
    (tmp_path / "sources.yaml").write_text("targets: {board: {}, smoke: {}}\n")
    assert _complete(app, (*args, "-t", "")) == ["board", "smoke"]
    assert _complete(app, (*args, "--target", "s")) == ["smoke"]
    if command[0] == "rtl":
        assert _complete(app, (*args, "--input", "demo.cpu", "-t", "")) == []


@pytest.mark.parametrize("track_sources", [True, False])
def test_rtl_targets_without_install_or_generated_files(
    tmp_path: Path, catalog: Catalog, *, track_sources: bool
) -> None:
    from vectra.tools.main import app

    recipe = write_rtl_recipe(
        tmp_path,
        Ref("demo.board/1.0"),
        f"    track_sources = {track_sources}\n"
        "    outputs = {'rtl': {'directory': 'missing'}}\n"
        "    requires = ('missing/1.0',)\n",
    )
    manifest = "sources.yaml" if track_sources else "rtl/sources.yaml"
    write_files(tmp_path, {manifest: "targets: {smoke: {tops: [tb, tb2, tb]}, build: {}}\n"})
    args = ["--conan-home", str(catalog._client.home), "rtl", "targets", "--recipe", str(recipe)]
    with trace_operations() as trace:
        result = runner.invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {
        "ref": "demo.board/1.0",
        "targets": {"smoke": ["tb", "tb2"], "build": []},
    }
    assert trace.installs == trace.package_downloads == trace.source_clones == 0
    assert runner.invoke(app, args).stdout.splitlines() == ["smoke tb tb2", "build"]


def test_rtl_targets_for_an_installed_input(tmp_path: Path) -> None:
    from vectra.tools.main import app

    recipe = tmp_path / "conanfile.py"
    recipe.touch()
    args = ["rtl", "targets", "--recipe", str(recipe), "--input", "demo.cpu", "--json"]
    missing = runner.invoke(app, args)
    assert missing.exit_code == 1
    assert "vectra install" in missing.output
    entry = {"ref": "demo.cpu/1.0#abcd", "name": "demo.cpu", "source": str(tmp_path / "cpu")}
    write_files(
        tmp_path,
        {
            ".vectra/inputs.yaml": yaml.safe_dump({"inputs": {"rtl": [entry]}}),
            "sources.yaml": "targets: {sim: {}}\n",
            "cpu/sources.yaml": "targets: {synth: {tops: [cpu]}}\n",
        },
    )
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"ref": entry["ref"], "targets": {"synth": ["cpu"]}}


def test_slang_completes_packaged_targets_and_tops_without_a_catalog(tmp_path: Path) -> None:
    app = typer.Typer(callback=lambda: None)
    add_slang_command(app, catalog_factory=lambda _: unavailable_catalog())
    recipe = tmp_path / "conanfile.py"
    recipe.touch()
    manifest = tmp_path / "rtl/sources.yaml"
    manifest.parent.mkdir()
    manifest.write_text("targets: {smoke: {tops: [demo_top]}}\n")
    args = ("slang", "--recipe", str(recipe))
    assert _complete(app, (*args, "-t", "")) == ["smoke"]
    assert _complete(app, (*args, "demo")) == ["demo_top"]
    assert _complete(app, (*args, "-t", "smoke", "demo")) == ["demo_top"]
    assert not _complete(app, (*args, "-t", "unknown", "demo"))
    manifest.write_text("targets: [")
    assert not _complete(app, (*args, "demo"))
    assert not _complete(app, (*args, "-t", "s"))


class _SimulationModel(str, Enum):
    BEHAVIORAL = "behavioral"
    GATE = "gate"


@pytest.mark.parametrize("enabled", [True, False])
def test_rtl_commands_agree_on_top_selection(
    tmp_path: Path, enabled: bool, capfd: pytest.CaptureFixture[str]
) -> None:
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
  synth: {filesets: [rtl]}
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
    manifest = project / "sources.yaml"
    manifest.write_text(f"sort_packages: {enabled}\n" + manifest.read_text())
    app = typer.Typer()

    @app.callback()
    def configure() -> None:
        pass

    add_slang_command(app, catalog_factory=lambda _: catalog)

    def invoke(command: str, *args: str) -> Result:
        return runner.invoke(app, [command, "--recipe", str(recipe), *args])

    ambiguous = invoke("slang")
    assert ambiguous.exit_code == 1
    assert "Select an RTL target with -t" in ambiguous.stderr
    no_top = invoke("slang", "-t", "synth")
    assert no_top.exit_code == 1
    assert "requires a top" in no_top.stderr and "sources.yaml" in no_top.stderr
    assert "bad default width" not in no_top.stderr

    for args, name in [
        (["-t", "synth", "typo"], "typo"),
        (["-t", "synth", "gated"], "gated"),
        (["-t", "synth", "model"], "model"),
        (["-t", "broken"], "typo"),
        (["-t", "sim", "tb_wrong"], "tb_wrong"),
    ]:
        result = invoke("slang", *args)
        assert result.exit_code == 1 and not result.stdout
        diagnostics = capfd.readouterr().err
        assert name in diagnostics
        assert "bad default width" not in diagnostics
        assert "Design errors" not in result.stderr
    for args in (
        ["-t", "synth", "top"],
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
    tmp_path: Path, capfd: pytest.CaptureFixture[str], *, valid: bool, excluded: bool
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
            "targets": {"synth": {"filesets": ["rtl"], "tops": ["top"]}},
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
            "synth",
        ],
    )
    assert result.exit_code == 1
    diagnostics = capfd.readouterr().err
    assert "unknown module 'intentionally_omitted'" in diagnostics
    assert ("unknown macro" in diagnostics) is (not valid)
    assert "defined later" not in diagnostics
    assert not (project / ".vectra/reports").exists()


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
    report = runner.invoke(app, ["slang", "--recipe", str(recipe)])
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
    recipe = write_rtl_recipe(project, Ref("ip.top/1.0"), '    requires = ("ip.library/1.0",)\n')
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
    leaf = publish(catalog, FIXTURE_RECIPE, local_record(release("leaf")))
    shared_path = write_rtl_recipe(
        tmp_path / "shared",
        release("shared").ref.without_revision(),
        f"    requires = ({str(leaf.ref)!r},)\n"
        "    track_sources = False\n"
        '    options = {"tracks": [7, 9], "layout": ["compact", "wide"]}\n'
        '    default_options = {"tracks": 7, "layout": "compact"}\n',
    )
    shared = catalog.publish(locked_recipe(catalog, shared_path))
    left, right = (
        publish(catalog, FIXTURE_RECIPE, local_record(release(side)), dependencies=(shared.ref,))
        for side in ("left", "right")
    )
    requires = tuple(str(record.ref.without_revision()) for record in (right, left))
    path = write_rtl_recipe(
        tmp_path / "project",
        Ref("demo.root/1.0"),
        f"    requires = {requires!r}\n"
        '    options = {"trace": [True, False]}\n'
        '    default_options = {"trace": False, "demo-ip.shared.release/*:tracks": 9}\n',
    )
    locked_recipe(catalog, path)
    app = typer.Typer(callback=lambda: None)
    add_tree_command(app, catalog_factory=lambda _: catalog)

    with trace_operations() as trace:
        result = runner.invoke(app, ["tree", "--recipe", str(path)])

    assert result.exit_code == 0, (result.output, result.exception)
    assert result.stdout.splitlines() == [
        "demo.root/1.0 [trace=False]",
        "├── demo-ip.left.release/v1 [runtime]",
        "│   └── demo-ip.shared.release/v1 [layout=compact, tracks=9] [runtime]",
        "│       └── demo-ip.leaf.release/v1 [runtime]",
        "└── demo-ip.right.release/v1 [runtime]",
        "    └── demo-ip.shared.release/v1 [layout=compact, tracks=9] [runtime] (*)",
    ]
    assert trace.installs == trace.package_downloads == trace.source_clones == 0
    assert trace.recipe_reads == 0

    _check_tree_json(app, path, shared.ref)


def _check_tree_json(app: typer.Typer, path: Path, shared_ref: Ref) -> None:
    with trace_operations() as trace:
        result = runner.invoke(app, ["tree", "--json", "--recipe", str(path)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["root"]["pkg_types"] == ["rtl"]
    assert data["root"]["ref"] == "demo.root/1.0"
    first, second = data["root"]["children"]
    node = first["children"][0]
    assert node["ref"] == str(shared_ref)
    assert node["pkg_types"] == ["rtl"]
    assert node["options"] == {"layout": "compact", "tracks": "9"}
    assert node["scope"] == "runtime" and not node["repeated"]
    assert second["children"][0]["repeated"]
    assert trace.installs == trace.package_downloads == trace.source_clones == 0
    assert trace.recipe_reads == 0


def test_tree_json_uses_the_recipes_own_output_manifest(catalog: Catalog, tmp_path: Path) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text(
        "from vectra.api import PackageRecipe\n"
        "class Recipe(PackageRecipe):\n"
        "    pkg_types = ('fixture',)\n"
        "    name = 'lab.board.reports.summary'\n"
        "    version = '2.0'\n"
        "    outputs = 'spec/deliverables.yml'\n"
    )
    locked_recipe(catalog, path)
    app = typer.Typer(callback=lambda: None)
    add_tree_command(app, catalog_factory=lambda _: catalog)
    result = runner.invoke(app, ["tree", "--json", "--recipe", str(path)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["output_manifest"] == "spec/deliverables.yml"
    assert data["root"]["ref"] == "lab.board.reports.summary/2.0"
    assert data["root"]["pkg_types"] == ["fixture"]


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
    assert catalog.get_with_sources(ref).is_editable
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
    git_commit(checkout, {path.name: rtl_recipe(Ref("soc.cpu.rtl/1.0"))}, push=True)
    record = catalog.publish(locked_recipe(catalog, path, commit=True))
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
    synth = write_rtl_recipe(checkout / "synth", Ref("soc.cpu.be.netlist/1.0"))
    route = write_rtl_recipe(checkout / "route", Ref("soc.cpu.be.result/1.0"))
    first, second = locked_recipe(catalog, synth), locked_recipe(catalog, route)
    git_commit(checkout, push=True)
    return catalog.publish(first), catalog.publish(second)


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
    installed = catalog.get_with_sources(second.ref)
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
    recipe = write_rtl_recipe(package, Ref("soc.cpu.rtl/1.0"))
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
    ref = Ref("soc.cpu.rtl/1.0")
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
            "targets": {"synth": {"filesets": list(filesets), "tops": ["top"]}},
        }
    )
    write_files(root, {"sources.yaml": manifest, **inputs})
    locked_recipe(catalog, recipe)
    app = typer.Typer(callback=lambda: None)
    add_slang_command(app, catalog_factory=lambda _: catalog)
    return runner.invoke(app, ["slang", "--recipe", str(recipe)])


@pytest.mark.parametrize("use", ["import words::*;", "words::word_t f;"])
def test_only_slang_decides_if_forward_references_are_valid(tmp_path: Path, use: str) -> None:
    result = _unit_check(
        tmp_path,
        {
            "top.sv": f"module top; {use} endmodule\n",
            "defs.svh": "package words; typedef int word_t; endpackage\n",
        },
        ["top.sv"],
        ["defs.svh"],
    )
    assert result.exit_code == 0, (result.stderr, result.exception)


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ("int x = not_declared;", "undeclared identifier 'not_declared'"),
        ("int x = `INC(4);", "unknown macro"),
        ("missing_cell u();", "unknown module 'missing_cell'"),
    ],
)
def test_native_diagnostics_have_no_vectra_hints(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], body: str, error: str
) -> None:
    result = _unit_check(
        tmp_path,
        {
            "top.sv": f"module top; {body} endmodule\n",
            "wrapper.sv": '`include "defs.svh"\n',
            "defs.svh": "`define INC(n) ((n) + 1)\n",
        },
        ["top.sv", "wrapper.sv"],
    )
    assert result.exit_code == 1, result.exception
    stderr = capfd.readouterr().err
    assert "top.sv:1:" in stderr and error in stderr
    assert "defined later" not in stderr and "Design errors" not in stderr


def test_slang_checks_the_sorted_file_list(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    result = _unit_check(
        tmp_path,
        {
            "a_macro.sv": "`define WIDTH 4\n",
            "top.sv": "module top; import words::*; endmodule\n",
            "words.sv": "package words; typedef logic [`WIDTH-1:0] word_t; endpackage\n",
        },
        ["*.sv"],
    )
    assert result.exit_code == 1
    stderr = capfd.readouterr().err
    assert "words.sv:1:" in stderr and "WIDTH" in stderr
    assert "earlier File Set" not in stderr
