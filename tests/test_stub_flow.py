"""Exercise the separate stage CLI with Git sources and a real local registry."""

from __future__ import annotations

import json
from contextlib import nullcontext
from http import HTTPStatus
from importlib import import_module
from pathlib import Path
from shlex import join
from shutil import copytree
from unittest.mock import PropertyMock, patch

import pytest
import vectra_dft as dft
import vectra_physical as physical
import yaml  # type: ignore[import-untyped]
from conan.api.subapi.workspace import WorkspaceAPI  # type: ignore[import-untyped]
from requests import PreparedRequest, Response, Session
from rich.text import Text
from typer import Typer
from typer.testing import CliRunner
from vectra_rtl import RtlMetadata, RtlResolver, RtlSources, source_list
from vectra_rtl.filters import has_rtl_inputs
from vectra_stub_flow.rtl.policy import HARD_MACRO, PHYSICAL_RTL, is_physical_block

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_git import (
    commit_lockfile,
    git_repository,
    git_upstream,
    write_files,
)
from tests.fixture_publication import publish, registry_refs
from tests.helpers import locked_recipe, resolve_published, write_rtl_recipe
from tests.operation_trace import trace_operations
from tests.rtl_corpus.projects import materialize
from tests.rtl_helpers import set_options
from tests.sandbox import Sandbox
from vectra._internal.conan.client import ConanClient
from vectra._internal.packages.history import BuildInput, History
from vectra._internal.packages.metadata import InterfaceData
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import Record, Ref
from vectra.api.runtime import Context, Result
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home

_EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "stub-flow"
_TECHLIB = Ref("techlib/1.0")
_SRAM_NAMES = ("sram-256x32", "sram-512x64")
_SOC_PHYSICAL = {"util.sv", "irq_router.sv", "stdcells.sv", "soc.sv"}
_SOC_SOURCES = _SOC_PHYSICAL | {"cpu.sv", "sram_256x32.sv", "sram_512x64.sv"}


@pytest.fixture
def stub_clis() -> dict[str, Typer]:
    apps = {}
    for team in ("rtl", "dft", "be"):
        app = import_module(f"vectra_stub_flow.{team}.cli").app
        assert isinstance(app, Typer)
        apps[team] = app
    return apps


def test_init_rtl_project_before_conan_setup(
    stub_clis: dict[str, Typer], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "counter"
    home = tmp_path / "conan"
    runner = CliRunner()
    app = stub_clis["rtl"]
    options = ["--conan-home", str(home)]
    result = runner.invoke(
        app, [*options, "init", "demo.counter", "--project-dir", str(root), "--version", "1.2.0"]
    )
    assert result.exit_code == 0, (result.output, result.exception)
    assert not home.exists()
    assert {path.name for path in root.iterdir()} == {
        "conanfile.py",
        "sources.yaml",
        ".gitignore",
    }

    monkeypatch.chdir(root)
    source = root / "counter.sv"
    source.write_text("module counter; endmodule\n")
    recipe = Catalog(configured_home(home)).read_recipe(root / "conanfile.py")
    assert recipe.name == "demo.counter"
    assert recipe.version == "1.2.0"
    locked = runner.invoke(app, [*options, "lock"])
    assert locked.exit_code == 0, locked.output
    assert (root / "conan.lock").is_file()
    inputs = runner.invoke(app, [*options, "slang", "counter"])
    assert inputs.exit_code == 0, (inputs.output, inputs.exception)
    assert yaml.safe_load(Path(".vectra/reports/slang.yaml").read_text())["output_files"] == [
        str(source)
    ]


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        (["--eda-vendor", "c"], ["cadence"]),
        (["slang", "--target", "s"], ["sim", "sim-trace", "synth"]),
        (["slang", "-t", "s"], ["sim", "sim-trace", "synth"]),
        (["slang", ""], ["soc"]),
        (["lint", "-t", "l"], ["lint"]),
        (["lint", "--recipe", "{recipe}", "--target", "fpga", "soc"], ["soc"]),
        (["simulate", "soc_"], ["soc_tb", "soc_trace_tb"]),
        (["simulate", "-t", "sim-trace", "soc_"], ["soc_trace_tb"]),
    ],
)
def test_rtl_shell_completion(
    stub_clis: dict[str, Typer],
    monkeypatch: pytest.MonkeyPatch,
    words: list[str],
    expected: list[str],
) -> None:
    recipe = _EXAMPLE / "projects/soc/rtl/conanfile.py"
    monkeypatch.chdir(_EXAMPLE if "{recipe}" in words else recipe.parent)
    argv = ["vectra-stub-rtl", *(str(recipe) if word == "{recipe}" else word for word in words)]
    result = CliRunner().invoke(
        stub_clis["rtl"],
        [],
        prog_name=argv[0],
        env={
            "_VECTRA_STUB_RTL_COMPLETE": "complete_bash",
            "COMP_WORDS": join(argv),
            "COMP_CWORD": str(len(argv) - 1),
        },
    )
    assert result.exit_code == 0, (result.output, result.exception)
    assert result.stdout.split() == expected
    assert result.stderr == ""


@pytest.mark.parametrize("command", ["slang", "lint", "simulate"])
def test_stub_flow_selects_top_only_as_an_argument(
    stub_clis: dict[str, Typer], monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    monkeypatch.chdir(_EXAMPLE / "projects/soc/rtl")
    result = CliRunner().invoke(stub_clis["rtl"], [command, "--top", "soc"])
    assert result.exit_code == 2, result.output
    assert "No such option: --top" in Text.from_ansi(result.stderr).plain


@pytest.mark.usefixtures("stub_clis")
def test_hard_macro_recipes_select_their_own_contracts(tmp_path: Path) -> None:
    hard_macro = import_module("vectra_stub_flow").HardMacro
    catalog = Catalog(configured_home(tmp_path / "conan"))
    inputs = import_module("vectra_stub_flow.inputs")
    with pytest.raises(InvalidPackage, match="different components"):
        inputs.Macro(rtl="demo-cpu--rtl/1.0", pnr="demo-gpu--pnr/1.0")
    soc = _EXAMPLE / "projects/soc"
    rtl_recipe = catalog.read_recipe(soc / "rtl/conanfile.py")
    assert isinstance(rtl_recipe, hard_macro.RtlRecipe)
    assert rtl_recipe.fixed_top
    assert rtl_recipe.result is RtlSources
    assert rtl_recipe.tags == (HARD_MACRO,)
    recipe = catalog.read_recipe(soc / "backend/pnr/conanfile.py")
    assert isinstance(recipe, hard_macro.PnRRecipe)
    assert {
        item.ref for item in recipe.resolve_inputs() if item.scope == "build" and item.inherit_pins
    } == {
        "demo-soc--synth/1.0",
        "demo-soc--scan-tcl/1.0",
    }
    physical = {item.ref for item in recipe.resolve_inputs() if item.pin}
    assert physical == {
        "demo-cpu--pnr/1.0",
        "techlib/1.0",
        *(f"{name}/1.0" for name in _SRAM_NAMES),
    }
    sim = catalog.read_recipe(soc / "dft/dft-sim/conanfile.py")
    (own_layout,) = sim.resolve_inputs()
    assert own_layout.ref == "demo-soc--pnr/1.0" and not own_layout.pin
    assert recipe.version == "1.0"
    assert recipe.package_ref == Ref("demo-soc--pnr/1.0")
    assert recipe._package_payload() is None


@pytest.mark.usefixtures("stub_clis")
def test_stub_input_roles_choose_scope_and_pin() -> None:
    roles = import_module("vectra_stub_flow.inputs")
    from vectra_stub_flow.inputs import build, rtl

    standalone = roles.tool_inputs((roles.Netlist("netlist/1.0"),), owner="layout")
    assert not next(standalone).inherit_pins
    runtime = list(
        roles.rtl_inputs(
            (
                rtl.source("cpu--rtl/1.0"),
                rtl.memory("sram/1.0"),
                rtl.technology("cells/1.0"),
                rtl.private_memory("local-sram/1.0"),
                rtl.private_technology("local-cells/1.0"),
                rtl.scripts("tools/1.0"),
            )
        )
    )
    assert [item.scope for item in runtime] == ["runtime"] * 5 + ["dev"]
    assert [item.pin for item in runtime] == [False, True, True, False, False, False]
    tools = list(
        roles.tool_inputs(
            (
                roles.Rtl("cpu--rtl/1.0"),
                build.memory("sram/1.0"),
                build.technology("cells/1.0"),
                build.private_memory("local-sram/1.0"),
                build.private_technology("local-cells/1.0"),
                build.scripts("tools/1.0"),
            )
        )
    )
    assert all(item.scope == "build" for item in tools)
    assert [item.pin for item in tools] == [item.pin for item in runtime]
    with pytest.raises(InvalidPackage, match="Unsupported RTL input"):
        list(roles.rtl_inputs((roles.Netlist("cpu--synth/1.0"),)))
    with pytest.raises(InvalidPackage, match=r"Use build\.macro_pnr"):
        list(roles.tool_inputs((roles.PnR("cpu--pnr/1.0"),)))
    with pytest.raises(InvalidPackage, match="Use PnR"):
        list(roles.tool_inputs((build.macro_pnr("soc--pnr/1.0"),), own_layout=True))
    with pytest.raises(InvalidPackage, match="use the rtl"):
        list(roles.rtl_inputs((build.memory("sram/1.0"),)))
    with pytest.raises(InvalidPackage, match="use the build"):
        list(roles.tool_inputs((rtl.scripts("tools/1.0"),)))


@pytest.mark.usefixtures("stub_clis")
def test_component_inputs_match_full_references() -> None:
    from vectra_stub_flow import naming
    from vectra_stub_flow.inputs import build

    roles = import_module("vectra_stub_flow.inputs")
    short = roles.Macro("demo-cpu", rtl="1.0#abc", pnr="3.2#def")
    full = roles.Macro(rtl="demo-cpu--rtl/1.0#abc", pnr="demo-cpu--pnr/3.2#def")
    assert short == full
    assert naming.stage_ref("demo-cpu", "dft-rtl", "1.0--beta#abc123") == Ref(
        "demo-cpu--dft-rtl/1.0--beta#abc123"
    )
    for name in ("cpu--", "cpu---rtl", "cpu--rtl--extra"):
        with pytest.raises(InvalidPackage, match="component--stage"):
            naming.component_name(name)
    assert list(roles.rtl_inputs((short,))) == list(roles.rtl_inputs((full,)))
    assert build.macro_pnr(Ref("layout/3.2")).ref == "layout/3.2"

    inputs = (
        roles.Netlist.own("2.1#abc"),
        roles.ScanTcl.own("1.2"),
        build.macro_pnr("cpu/3.2#def"),
    )
    explicit = (
        roles.Netlist("demo-soc--synth/2.1#abc"),
        roles.ScanTcl("demo-soc--scan-tcl/1.2"),
        build.macro_pnr("cpu--pnr/3.2#def"),
    )
    expanded = list(roles.tool_inputs(inputs, owner="demo-soc--pnr"))
    assert expanded == list(roles.tool_inputs(explicit, owner="demo-soc--pnr"))
    other = list(roles.tool_inputs(inputs, owner="other--pnr"))
    assert other[0].ref == "other--synth/2.1#abc"
    assert other[-1] == expanded[-1]


@pytest.mark.usefixtures("stub_clis")
def test_relative_inputs_are_checked_when_loading_a_recipe() -> None:
    roles = import_module("vectra_stub_flow.inputs")
    hard_macro = import_module("vectra_stub_flow").HardMacro
    netlist = roles.Netlist.own("2.1")
    with pytest.raises(InvalidPackage, match=r"Netlist\.own.*component--stage"):
        type("Standalone", (hard_macro.PnRRecipe,), {"name": "layout", "inputs": (netlist,)})
    with pytest.raises(InvalidPackage, match=r"cpu--synth.*cannot depend on itself"):
        type("Self", (hard_macro.PnRRecipe,), {"name": "cpu--synth", "inputs": (netlist,)})
    duplicates = (netlist, roles.Netlist("cpu--synth/2.0"))
    with pytest.raises(InvalidPackage, match=r"cpu--synth.*only once"):
        type("Duplicate", (hard_macro.PnRRecipe,), {"name": "cpu--pnr", "inputs": duplicates})


def _call(
    app: Typer, home: Path, command: str, recipe_path: Path | None = None, *flags: str
) -> dict[str, object]:
    args = ["--conan-home", str(home), command]
    if recipe_path is not None:
        args.append(str(recipe_path))
    result = CliRunner().invoke(app, [*args, *flags])
    assert result.exit_code == 0, (result.output, result.exception)
    data = json.loads(result.stdout)
    assert isinstance(data, dict)
    return data


def test_workspace_lint_reuses_conan_storage_and_workspace_info(
    stub_clis: dict[str, Typer], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = configured_home(tmp_path / "conan")
    catalog = Catalog(home)
    workspace = Workspace(catalog, tmp_path / "conanws.yml")
    helpers = ("clock", "reset")
    for name in helpers:
        directory = tmp_path / name
        write_rtl_recipe(directory, Ref(f"demo.{name}/1.0"))
        (directory / f"{name}.sv").write_text(f"module {name}; endmodule\n")
        (directory / "sources.yaml").write_text(
            f"filesets: {{rtl: {{add: [{name}.sv]}}}}\ntargets: {{default: {{filesets: [rtl]}}}}\n"
        )
        workspace.add(directory)

    requirements = tuple(f"demo.{name}/1.0" for name in helpers)
    top = tmp_path / "top"
    recipe = write_rtl_recipe(top, Ref("demo.top/1.0"), f"    requires = {requirements!r}\n")
    (top / "top.sv").write_text("module top; endmodule\n")
    (top / "sources.yaml").write_text(
        "filesets: {rtl: {add: [top.sv]}}\ntargets: {lint: {filesets: [rtl], tops: [top]}}\n"
    )
    monkeypatch.chdir(top)
    locked_recipe(catalog, recipe)

    with (
        patch.object(
            ConanClient,
            "cache_directory",
            new_callable=PropertyMock,
            return_value=catalog._client.cache_directory,
        ) as cache,
        patch.object(
            WorkspaceAPI, "packages", autospec=True, side_effect=WorkspaceAPI.packages
        ) as workspace_packages,
        trace_operations() as trace,
    ):
        result = _call(stub_clis["rtl"], home, "lint")

    _assert_source_names(result, {"clock.sv", "reset.sv", "top.sv"})
    assert [command[:2] for command in trace.commands] == [("graph", "info")]
    assert trace.source_clones == 0
    cache.assert_called_once()
    assert workspace_packages.call_count == 2  # Recipe inspection and graph resolution.


def _publish_route(
    apps: dict[str, Typer], server: LocalServer, sandbox: Sandbox, component: str
) -> dict[str, Ref]:
    publications = {}
    route = (
        ("rtl", "publish", "rtl/conanfile.py"),
        ("dft", "dft-rtl", "dft/dft-rtl/conanfile.py"),
        ("be", "synth", "backend/synth/conanfile.py"),
        ("dft", "scan-tcl", "dft/scan-tcl/conanfile.py"),
        ("be", "pnr", "backend/pnr/conanfile.py"),
        ("dft", "dft-sim", "dft/dft-sim/conanfile.py"),
    )
    for team, command, path in route:
        home = server.configure(sandbox.root / f"{component}-{command}")
        recipe = sandbox.projects / component / path
        _commit_stage_lock(apps[team], home, recipe)
        flags = () if team == "rtl" else ("--publish",)
        if flags and component == "soc":
            _check_local_stage(apps[team], home, command, recipe)
        if component == "soc" and command == "pnr":
            _check_incomplete_result(apps[team], home, recipe)
        with trace_operations() as trace:
            result = _call(apps[team], home, command, recipe, *flags)
        if flags:
            graphs = [cmd for cmd in trace.commands if cmd[:2] == ("graph", "info")]
            assert len(graphs) == 1, graphs
        coordinates = result["ref"]
        assert isinstance(coordinates, dict)
        ref = Ref.from_fields(**coordinates)
        stage = "rtl" if team == "rtl" else command
        assert ref.package_name == f"demo-{component}--{stage}"
        assert ref.version == "1.0" and ref.revision
        publications[team if team == "rtl" else command] = ref
    return publications


def _check_local_stage(app: Typer, home: Path, command: str, recipe: Path) -> None:
    catalog = Catalog(home)
    before = registry_refs(catalog)
    with trace_operations() as trace:
        result = _call(app, home, command, recipe)
    graph_resolutions = [args for args in trace.commands if args[:2] == ("graph", "info")]
    assert len(graph_resolutions) == 1
    if command in ("synth", "pnr"):
        assert trace.source_clones == 0
    assert result["stage"] == command
    outputs = result["outputs"]
    assert isinstance(outputs, dict) and outputs
    for filename in outputs.values():
        path = Path(filename)
        assert path.is_relative_to(recipe.parent / ".build")
        assert json.loads(path.read_text())["stage"] == command
    assert registry_refs(catalog) == before


def _check_incomplete_result(app: Typer, home: Path, recipe: Path) -> None:
    backend = import_module("vectra_stub_flow.be.stages")
    missing_file = recipe.parent / "missing.gds"
    results = (
        (
            {"lef": Path("soc.lef")},
            "is missing outputs: gds, liberty, routed-netlist",
        ),
        (
            dict.fromkeys(("gds", "liberty", "lef", "routed-netlist"), missing_file),
            f"is not a regular file: {missing_file}",
        ),
    )
    for outputs, expected in results:
        for flags in ([], ["--publish"]):
            with (
                patch.object(
                    backend,
                    "write_outputs",
                    return_value=Result(outputs),
                ) as run,
                trace_operations() as trace,
            ):
                result = CliRunner().invoke(
                    app, ["--conan-home", str(home), "pnr", str(recipe), *flags]
                )
            run.assert_called_once()
            assert result.exit_code == 1
            assert expected in result.stderr
            assert not any(args[0] == "export-pkg" for args in trace.commands)


def _commit_stage_lock(app: Typer, home: Path, recipe: Path) -> None:
    result = CliRunner().invoke(app, ["--conan-home", str(home), "lock", str(recipe)])
    assert result.exit_code == 0, (result.output, result.exception)
    commit_lockfile(recipe.with_name("conan.lock"))


@pytest.mark.parametrize("initialized", [False, True], ids=["fresh-home", "cache-without-profile"])
def test_rtl_lock_reports_missing_profile_in_the_selected_home(
    stub_clis: dict[str, Typer], tmp_path: Path, *, initialized: bool
) -> None:
    home = tmp_path / "conan"
    if initialized:
        configured_home(home)
        (home / "profiles/default").unlink()
    recipe = write_rtl_recipe(tmp_path / "project", Ref("demo.lint/1.0"))
    result = CliRunner().invoke(stub_clis["rtl"], ["--conan-home", str(home), "lock", str(recipe)])
    assert result.exit_code == 1, (result.output, result.exception)
    assert result.stdout == ""
    assert "Could not create the dependency lockfile" in result.stderr
    assert f"default build profile '{home / 'profiles/default'}' doesn't exist" in result.stderr
    assert "conan profile detect" in result.stderr
    assert not recipe.with_name("conan.lock").exists()
    assert not (home / "profiles/default").exists()


@pytest.mark.parametrize("separate_profiles", [False, True], ids=["default", "separate-host-build"])
def test_rtl_lock_and_lint_use_the_configured_profiles(
    stub_clis: dict[str, Typer], tmp_path: Path, *, separate_profiles: bool
) -> None:
    home = configured_home(tmp_path / "conan")
    profiles = home / "profiles"
    if separate_profiles:
        profile = (profiles / "default").read_text()
        (profiles / "default").unlink()
        (profiles / "host").write_text(profile.replace("Release", "Debug"))
        (profiles / "build").write_text(profile)
        (home / "global.conf").write_text(
            "core:default_profile=host\ncore:default_build_profile=build\n"
        )
    before = {path.name: path.read_bytes() for path in profiles.iterdir()}
    recipe = write_rtl_recipe(tmp_path / "project", Ref("demo.lint/1.0"))
    write_files(
        recipe.parent,
        {
            "sources.yaml": (
                "filesets: {rtl: {add: [top.sv]}}\n"
                "targets: {lint: {filesets: [rtl], tops: [top]}}\n"
            ),
            "top.sv": "module top; endmodule\n",
        },
    )
    flags = ["--conan-home", str(home), "--log-level", "status"]
    lock = CliRunner().invoke(stub_clis["rtl"], [*flags, "lock", str(recipe)])
    assert lock.exit_code == 0, (lock.output, lock.exception)
    lint = CliRunner().invoke(stub_clis["rtl"], [*flags, "lint", "--recipe", str(recipe)])
    assert lint.exit_code == 0, (lint.output, lint.exception)
    host = profiles / ("host" if separate_profiles else "default")
    build = profiles / ("build" if separate_profiles else "default")
    assert f"vectra: Conan profiles for lock: host={host}, build={build}" in lock.stderr
    assert "vectra: Running RTL lint..." in lint.stderr
    assert "vectra: Running RTL lint completed in " in lint.stderr
    assert "Profile host:" in lint.stderr
    assert (
        f"build_type={'Debug' if separate_profiles else 'Release'}"
        in lint.stderr.partition("Profile build:")[0]
    )
    assert "build_type=Release" in lint.stderr.partition("Profile build:")[2]
    assert "Conan profiles for graph" not in lint.stderr
    assert json.loads(lint.stdout)["sources"] == ["top.sv"]
    assert {path.name: path.read_bytes() for path in profiles.iterdir()} == before


def test_rtl_cli_names_the_failed_checkout_in_a_batch(
    stub_clis: dict[str, Typer], catalog: Catalog, tmp_path: Path
) -> None:
    def dependency(name: str) -> Record:
        root = git_repository(tmp_path / name, {"cell.sv": "module cell_impl; endmodule"})
        return publish(
            catalog,
            FIXTURE_RECIPE,
            PackageInput(
                Ref(f"{name}/1.0"),
                source=root,
                interfaces={
                    "vectra.rtl": InterfaceData(version="1.0", metadata={"rtl_kind": "soft-ip"})
                },
            ),
        )

    dependency("demo.good")
    broken = dependency("demo.broken")
    recipe = write_rtl_recipe(
        tmp_path / "consumer",
        Ref("demo.top/1.0"),
        '    requires = ("demo.good/1.0", "demo.broken/1.0")\n',
    )
    write_files(
        recipe.parent,
        {"sources.yaml": "filesets: {rtl: {add: [top.sv]}}\n", "top.sv": "module top; endmodule"},
    )
    locked_recipe(catalog, recipe)
    (tmp_path / "demo.broken").rename(tmp_path / "unavailable")
    with trace_operations() as trace:
        result = CliRunner().invoke(
            stub_clis["rtl"],
            ["--conan-home", str(catalog._client.home), "lint", "--recipe", str(recipe)],
        )
    assert result.exit_code == 1, (result.output, result.exception)
    assert trace.installs == 1
    assert "Could not retrieve package contents" in result.stderr
    assert f"Git checkout failed for {broken.ref}" in result.stderr
    assert "demo.good" not in result.stderr
    assert "Requested packages:" not in result.stderr


def test_rtl_lint_reports_a_broken_profile_include_even_in_quiet_mode(
    stub_clis: dict[str, Typer], tmp_path: Path
) -> None:
    home = configured_home(tmp_path / "conan")
    recipe = write_rtl_recipe(tmp_path / "project", Ref("demo.lint/1.0"))
    locked_recipe(Catalog(home), recipe)
    (home / "profiles/host").write_text("include(missing-host-base)\n")
    (home / "global.conf").write_text("core:default_profile=host\n")
    result = CliRunner().invoke(
        stub_clis["rtl"],
        ["--conan-home", str(home), "--log-level", "quiet", "lint", "--recipe", str(recipe)],
    )
    assert result.exit_code == 1, (result.output, result.exception)
    assert result.stdout == ""
    assert "Could not resolve dependencies" in result.stderr
    assert f"Error reading '{home / 'profiles/host'}' profile" in result.stderr
    assert "Profile not found: missing-host-base" in result.stderr


@pytest.mark.parametrize("command", ["lint", "simulate"])
def test_rtl_checks_require_explicit_sources_for_a_top(
    stub_clis: dict[str, Typer], tmp_path: Path, command: str
) -> None:
    home = configured_home(tmp_path / "conan")
    recipe = write_rtl_recipe(tmp_path / "project", Ref("demo.empty/1.0"))
    locked_recipe(Catalog(home), recipe)
    args = ["--conan-home", str(home), command, "top", "--recipe", str(recipe), "-t", "default"]
    runner = CliRunner()

    empty = runner.invoke(stub_clis["rtl"], args)
    assert empty.exit_code == 1, (empty.output, empty.exception)
    assert "No RTL inputs for target" in empty.stderr

    write_files(
        recipe.parent,
        {
            "sources.yaml": (
                "filesets: {rtl: {vlibs: [library]}}\ntargets: {default: {filesets: [rtl]}}\n"
            ),
            "library/top.v": "module top; endmodule\n",
        },
    )
    library_only = runner.invoke(stub_clis["rtl"], args)
    assert library_only.exit_code == 1, (library_only.output, library_only.exception)
    assert "HDL sources in add" in library_only.stderr


def test_rtl_lint_skips_ignored_checkout_content_and_identifies_an_unmatched_glob(
    stub_clis: dict[str, Typer], tmp_path: Path
) -> None:
    home = configured_home(tmp_path / "conan")
    recipe = write_rtl_recipe(tmp_path / "project", Ref("demo.discovery/1.0"))
    write_files(
        recipe.parent,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\ntargets: {default: {filesets: [rtl]}}\n",
            ".gitignore": ".venv/\ngenerated.sv\n",
            "top.sv": "module top; endmodule\n",
        },
    )
    git_repository(recipe.parent)
    venv = recipe.parent / ".venv/bin"
    venv.mkdir(parents=True)
    executable = tmp_path / "python"
    executable.touch()
    (venv / "python").symlink_to(executable)
    (recipe.parent / "generated.sv").write_text("module generated; endmodule\n")
    locked_recipe(Catalog(home), recipe)
    args = ["--conan-home", str(home), "lint", "--recipe", str(recipe)]
    runner = CliRunner()

    result = runner.invoke(stub_clis["rtl"], args)
    assert result.exit_code == 0, (result.output, result.exception)
    assert json.loads(result.stdout)["sources"] == ["top.sv"]

    manifest = recipe.with_name("sources.yaml")
    manifest.write_text(
        "filesets: {rtl: {add: ['missing/**/*.sv']}}\ntargets: {default: {filesets: [rtl]}}\n"
    )
    missing = runner.invoke(stub_clis["rtl"], args)
    assert missing.exit_code == 1, (missing.output, missing.exception)
    assert str(manifest) in missing.stderr
    assert "File Set 'rtl'" in missing.stderr
    assert "missing/**/*.sv" in missing.stderr


@pytest.mark.conan_remote
@pytest.mark.parametrize(
    "case",
    [
        ("soft-ip", "filesets: {rtl: {add: [missing.sv]}}", "missing.sv"),
        ("hard-macro", "filesets: {rtl: {add: [top.sv]}}", "unknown module 'absent'"),
    ],
)
def test_rtl_publish_leaves_source_checks_to_ci(
    stub_clis: dict[str, Typer],
    conan_server: LocalServer,
    tmp_path: Path,
    case: tuple[str, str, str],
) -> None:
    kind, manifest, diagnostic = case
    home = conan_server.configure(tmp_path / "conan")
    recipe = write_rtl_recipe(
        tmp_path / "project",
        Ref("demo.release/1.0"),
        f"    fixed_top = {kind == 'hard-macro'}\n",
    )
    write_files(
        recipe.parent,
        {
            "sources.yaml": f"{manifest}\ntargets: {{default: {{filesets: [rtl], tops: [top]}}}}\n",
            "top.sv": "module top; absent u(); endmodule\n",
        },
    )
    git_repository(recipe.parent)
    git_upstream(recipe.parent, tmp_path / "origin.git")
    locked_recipe(Catalog(home), recipe, commit=True)
    args = ["--conan-home", str(home), "--log-level", "debug"]
    check = CliRunner().invoke(
        stub_clis["rtl"],
        [*args, "slang", "--recipe", str(recipe), "-o", str(tmp_path / "slang.yaml")],
    )
    assert check.exit_code == 1, (check.output, check.exception)
    assert diagnostic in check.stderr

    with trace_operations() as trace:
        result = CliRunner().invoke(stub_clis["rtl"], [*args, "publish", str(recipe)])
    assert result.exit_code == 0, (result.output, result.exception)
    assert "RTL resolution:" not in result.stderr
    commands = {command[0] for command in trace.commands}
    assert {"export-pkg", "upload"} <= commands
    assert commands.isdisjoint({"graph", "install", "build", "create", "test"})
    record = json.loads(result.stdout)
    assert record["ref"]["revision"]
    assert record["has_source"]
    if kind == "hard-macro":
        assert record["interfaces"]["vectra.rtl"]["metadata"]["rtl"] == {"top": "top"}


@pytest.mark.conan_remote
@pytest.mark.parametrize("failure", ["export-pkg", "upload"])
def test_rtl_publish_reports_native_conan_errors_in_quiet_mode(
    stub_clis: dict[str, Typer], conan_server: LocalServer, tmp_path: Path, failure: str
) -> None:
    home = conan_server.configure(tmp_path / "conan")
    recipe = write_rtl_recipe(tmp_path / "project", Ref("demo.report/1.0"))
    write_files(
        recipe.parent,
        {
            "sources.yaml": (
                "filesets: {rtl: {add: [top.sv]}}\ntargets: {default: {filesets: [rtl]}}\n"
            ),
            "top.sv": "module top; endmodule\n",
        },
    )
    git_repository(recipe.parent)
    git_upstream(recipe.parent, tmp_path / "origin.git")
    locked_recipe(Catalog(home), recipe, commit=True)
    send = Session.send

    def reject_upload(session: Session, request: PreparedRequest, **kwargs: object) -> Response:
        url = request.url
        if request.method != "PUT" or url is None or not url.startswith(conan_server.url + "/"):
            return send(session, request, **kwargs)
        response = Response()
        response.status_code = HTTPStatus.BAD_REQUEST
        response.headers["Content-Type"] = "text/plain"
        response._content = b"Registry rejected the archive"
        response.url = url
        return response

    from vectra._internal.publication.preparation import Publication

    with (
        patch.object(Session, "send", autospec=True, side_effect=reject_upload),
        patch.object(
            Publication, "copy_files", side_effect=ValueError("Package hook rejected the artifact")
        )
        if failure == "export-pkg"
        else nullcontext(),
    ):
        result = CliRunner().invoke(
            stub_clis["rtl"],
            ["--conan-home", str(home), "--log-level", "status", "publish", str(recipe)],
            env={"CONAN_LOG_LEVEL": "quiet"},
        )

    assert result.exit_code == 1, (result.output, result.exception)
    assert result.stdout == ""
    assert "Computing dependency graph" not in result.stderr
    assert "vectra: Preparing demo.report/1.0 for publication" in result.stderr
    if failure == "export-pkg":
        assert "Could not prepare the package" in result.stderr
        assert "Package hook rejected the artifact" in result.stderr
    else:
        assert "Could not publish the package" in result.stderr
        assert "Error uploading file:" in result.stderr
        assert "Registry rejected the archive" in result.stderr


@pytest.mark.parametrize(
    ("flag", "environment"),
    [
        (None, None),
        ("quiet", None),
        ("debug", None),
        ("quiet", "status"),
    ],
)
def test_lock_uses_the_global_log_level_and_keeps_stdout_machine_readable(
    stub_clis: dict[str, Typer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    flag: str | None,
    environment: str | None,
) -> None:
    monkeypatch.delenv("CONAN_LOG_LEVEL", raising=False)
    if environment is not None:
        monkeypatch.setenv("CONAN_LOG_LEVEL", environment)
    home = configured_home(tmp_path / "conan")
    recipe = write_rtl_recipe(
        tmp_path / "project",
        Ref("demo.dotted/1.0"),
        '    def configure(self):\n        self.output.warning("Independent recipe warning")\n',
    )
    options = ["--log-level", flag] if flag is not None else []
    result = CliRunner().invoke(
        stub_clis["rtl"], ["--conan-home", str(home), *options, "lock", str(recipe)]
    )
    assert result.exit_code == 0, (result.output, result.exception)
    assert result.stdout == f"{recipe.with_name('conan.lock')}\n"
    effective = environment or flag or "warning"
    assert ("Independent recipe warning" in result.stderr) is (effective != "quiet")
    assert ("Computing dependency graph" in result.stderr) is (effective in {"status", "debug"})
    assert ("Conan profiles for lock" in result.stderr) is (effective in {"status", "debug"})
    assert "Name containing special chars" not in result.stderr


def test_cli_appends_progress_and_errors_to_the_log_file(
    stub_clis: dict[str, Typer], tmp_path: Path
) -> None:
    home = configured_home(tmp_path / "conan")
    recipe = write_rtl_recipe(tmp_path / "project", Ref("demo.log/1.0"))
    log = tmp_path / "vectra.log"
    previous = "Previous command\n"
    log.write_text(previous, encoding="utf-8")
    args = ["--conan-home", str(home), "--log-level", "status", "--log-file", str(log)]
    runner = CliRunner()
    result = runner.invoke(
        stub_clis["rtl"], [*args, "lock", str(recipe)], env={"CLICOLOR_FORCE": "1"}, color=True
    )
    assert result.exit_code == 0, (result.output, result.exception)
    assert result.stdout == f"{recipe.with_name('conan.lock')}\n"
    assert "Computing dependency graph" in result.stderr
    assert "\x1b[" in result.stderr
    assert log.read_text(encoding="utf-8") == previous + Text.from_ansi(result.stderr).plain

    failed = runner.invoke(
        stub_clis["rtl"],
        [*args, "lock", str(recipe)],
        env={"CONAN_DEFAULT_BUILD_PROFILE": "missing"},
    )
    assert failed.exit_code == 1, (failed.output, failed.exception)
    assert failed.stdout == ""
    assert "default build profile" in failed.stderr
    assert (
        log.read_text(encoding="utf-8")
        == previous + Text.from_ansi(result.stderr + failed.stderr).plain
    )


@pytest.mark.parametrize("level", ["quiet", "status", "debug"])
def test_cli_logs_vectra_source_resolution(
    stub_clis: dict[str, Typer], tmp_path: Path, level: str
) -> None:
    home = configured_home(tmp_path / "conan")
    recipe = write_rtl_recipe(tmp_path / "project", Ref("demo.sources/1.0"))
    write_files(
        recipe.parent,
        {
            "sources.yaml": (
                "filesets: {rtl: {add: [top.sv]}}\ntargets: {default: {filesets: [rtl]}}\n"
            ),
            "top.sv": "module top; endmodule\n",
        },
    )
    locked_recipe(Catalog(home), recipe)
    log = tmp_path / "vectra.log"
    result = CliRunner().invoke(
        stub_clis["rtl"],
        [
            "--conan-home",
            str(home),
            "--log-level",
            level,
            "--log-file",
            str(log),
            "slang",
            "-o",
            str(tmp_path / "slang.yaml"),
            "--recipe",
            str(recipe),
            "top",
        ],
        env={"CONAN_LOG_LEVEL": "quiet"},
    )
    assert result.exit_code == 0, (result.output, result.exception)
    assert "compilation passed" in result.stdout
    assert ("vectra: Collected RTL inputs (files=1" in result.stderr) is (level != "quiet")
    assert ("\n    RTL inputs for demo.sources/1.0" in result.stderr) is (level == "debug")
    assert "Computing dependency graph" not in result.stderr
    assert log.read_text(encoding="utf-8") == result.stderr


def _lock_development(app: Typer, home: Path, recipe: Path) -> None:
    result = CliRunner().invoke(app, ["--conan-home", str(home), "lock", str(recipe), "--dev"])
    assert result.exit_code == 0, (result.output, result.exception)


def _check_lint(apps: dict[str, Typer], home: Path, projects: Path, synth: Ref) -> None:
    reader = Catalog(home)
    rtl_recipe_path = projects / "soc/rtl/conanfile.py"
    before_lint = registry_refs(reader)
    with trace_operations() as trace:
        synth_lint = _call(apps["be"], home, "lint", projects / "soc/backend/synth/conanfile.py")
    assert trace.source_clones == 0
    for component in ("stdlib", "irq-router"):
        package = reader.info(Ref(f"{component}/1.0"))
        assert not is_physical_block(RtlSources(package))
        assert package.interfaces[RtlSources.id].version == RtlSources.version
    assert _call(
        apps["rtl"],
        home,
        "lint",
        None,
        "--recipe",
        str(projects / "stdlib/rtl/conanfile.py"),
        "util",
    )["sources"] == ["util.sv"]
    assert _call(
        apps["rtl"],
        home,
        "lint",
        None,
        "--recipe",
        str(projects / "irq-router/rtl/conanfile.py"),
        "irq_router",
    )["sources"] == ["irq_router.sv"]
    _assert_source_names(
        _call(apps["rtl"], home, "lint", None, "--recipe", str(rtl_recipe_path)),
        _SOC_SOURCES,
    )
    _lock_development(apps["rtl"], home, rtl_recipe_path)
    physical = _call(
        apps["rtl"],
        home,
        "lint",
        None,
        "--recipe",
        str(rtl_recipe_path),
        "--physical",
        "soc",
        "--target",
        "fpga",
    )
    _check_paired_views(reader, rtl_recipe_path)
    _assert_source_names(physical, _SOC_PHYSICAL)
    assert physical["defines"] == ["SOC_FPGA"]
    macro_files = physical["macro_files"]
    assert isinstance(macro_files, list)
    assert set(macro_files) == {
        f"{component}.{extension}"
        for component in ("demo-cpu", *_SRAM_NAMES)
        for extension in ("lef", "lib")
    }
    inputs = synth_lint["build_inputs"]
    assert isinstance(inputs, dict)
    assert synth_lint["dependencies"] == {}
    assert "demo-cpu--pnr" in inputs
    assert "dft.sv" in inputs["demo-soc--dft-rtl"]["files"]
    tool_inputs = json.loads(reader.get(synth).files["netlist.v"].read_text())["tool_inputs"]
    assert tool_inputs["rtl"] == ["dft.sv"]
    assert tool_inputs["macro_liberty"] == [f"{name}.lib" for name in ("demo-cpu", *_SRAM_NAMES)]
    assert tool_inputs["macro_lef"] == [f"{name}.lef" for name in ("demo-cpu", *_SRAM_NAMES)]
    assert "macro_gds" not in tool_inputs
    assert "techlib_gds" not in tool_inputs
    _check_macro_views(synth_lint, ("lib", "lef"))
    assert "tool_inputs" not in synth_lint
    dft_lint = _call(apps["dft"], home, "lint", projects / "soc/dft/dft-rtl/conanfile.py")
    _assert_source_names(dft_lint, _SOC_PHYSICAL)
    assert (
        _call(apps["dft"], home, "lint", projects / "soc/dft/scan-tcl/conanfile.py")["stage"]
        == "scan-tcl"
    )
    assert registry_refs(reader) == before_lint


def _check_rtl_input(catalog: Catalog, root: Path, cpu: dict[str, Ref], app: Typer) -> None:
    root.mkdir()
    (root / "sources.yaml").write_text("targets: {synth: {tops: [top]}}\n")
    path = root / "conanfile.py"
    recipe = """from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import rtl

class Recipe(HardMacro.RtlRecipe):
    name = "rtl-consumer"
    version = "1.0"
    inputs = (rtl.source("{ref}"),)
"""
    path.write_text(recipe.format(ref="demo-cpu--rtl/1.0"))
    expected = import_module("vectra_stub_flow").HardMacro.MacroContext
    ctx = catalog.prepare(locked_recipe(catalog, path), expected=expected, dev=True).context
    assert not ctx.macros and not ctx.dev_inputs
    assert is_physical_block(ctx.dependencies.one(RtlSources, name="demo-cpu--rtl"))
    assert ctx.sources(target="synth", resolver=PHYSICAL_RTL).omitted_dependencies == (cpu["rtl"],)

    path.write_text(recipe.format(ref="demo-cpu--pnr/1.0"))
    wrong = locked_recipe(catalog, path)
    message = r"expects RtlSources.*demo-cpu--pnr.*vectra.physical.routed-design 2.1"
    with pytest.raises(InvalidPackage, match=message):
        catalog.prepare(wrong)
    with pytest.raises(InvalidPackage, match=message):
        source_list(catalog, wrong, target="synth")
    result = CliRunner().invoke(
        app,
        [
            "--conan-home",
            str(catalog._client.home),
            "slang",
            "--recipe",
            str(path),
            "-t",
            "synth",
            "-o",
            str(root / "slang.yaml"),
        ],
    )
    assert result.exit_code != 0
    assert "expects RtlSources" in result.output and "demo-cpu--pnr" in result.output


def _check_paired_views(catalog: Catalog, path: Path) -> None:
    recipe = catalog.read_recipe(path)
    expected = import_module("vectra_stub_flow").HardMacro.MacroContext
    ordinary = catalog.prepare(recipe, expected=expected).context
    assert not ordinary.dev_inputs
    assert ordinary.macros[0].pnr is None
    dev = catalog.prepare(recipe, expected=expected, dev=True).context
    (macro,) = dev.macros
    assert macro.rtl.ref.package_name == "demo-cpu--rtl"
    assert macro.pnr.ref.package_name == "demo-cpu--pnr"
    assert isinstance(macro.pnr, import_module("vectra_stub_flow.rtl.packages").PhysicalModel)
    assert macro.pnr.physical.published_version == "1.0"
    assert macro.pnr is dev.dev_inputs["demo-cpu--pnr"]
    assert not hasattr(macro.pnr, "gds")
    assert dev.built_from(macro.pnr, macro.rtl)
    assert "demo-cpu--pnr" not in dev.dependencies


def _check_macro_views(report: dict[str, object], extensions: tuple[str, ...]) -> None:
    macros = report["macros"]
    assert isinstance(macros, dict)
    assert set(macros) == {"demo-cpu--pnr", *_SRAM_NAMES}
    for name, macro in macros.items():
        design = name.removesuffix("--pnr")
        assert macro["files"] == sorted(f"{design}.{extension}" for extension in extensions)


def _check_rtl_tool_inputs(app: Typer, home: Path) -> None:
    catalog = Catalog(home)
    published = registry_refs(catalog)
    lint = _call(app, home, "lint", None, "soc", "--target", "fpga")
    assert lint["check"] == "lint"
    assert "stage" not in lint
    _assert_source_names(lint, _SOC_SOURCES)
    assert lint["tops"] == ["soc"]
    assert lint["defines"] == ["SOC_FPGA"]
    ci_lint = _call(app, home, "lint", None, "soc")
    assert ci_lint["tops"] == ["soc"]
    assert ci_lint["defines"] == ["SOC_LINT"]
    arbitrary_top = _call(app, home, "lint", None, "soc_trace_tb", "--target", "sim")
    assert arbitrary_top["tops"] == ["soc_trace_tb"]

    one = _call(app, home, "simulate", None, "soc_trace_tb")
    assert one["check"] == "simulate"
    assert "stage" not in one
    one_bench = one["testbenches"]
    assert isinstance(one_bench, dict)
    assert tuple(one_bench) == ("soc_trace_tb",)
    _check_testbench(
        one_bench["soc_trace_tb"], "soc_trace_tb", "SOC_SIM", included=("soc_tb", "soc_trace_tb")
    )
    with trace_operations() as trace:
        all_benches = _call(app, home, "simulate")["testbenches"]
    assert sum(cmd[:2] == ("graph", "info") for cmd in trace.commands) == 1
    assert isinstance(all_benches, dict)
    assert tuple(all_benches) == ("soc_tb", "soc_trace_tb")
    for name, result in all_benches.items():
        _check_testbench(result, name, "SOC_SIM", included=("soc_tb", "soc_trace_tb"))
    traced = _call(app, home, "simulate", None, "--target", "sim-trace")["testbenches"]
    assert isinstance(traced, dict) and tuple(traced) == ("soc_trace_tb",)
    _check_testbench(
        traced["soc_trace_tb"],
        "soc_trace_tb",
        "IRQ_ROUTER_TRACE",
        "SOC_SIM",
        included=("soc_tb", "soc_trace_tb"),
    )
    assert registry_refs(catalog) == published


def _assert_source_names(report: dict[str, object], expected: set[str]) -> None:
    sources = report["sources"]
    assert isinstance(sources, list)
    assert sorted(sources) == sorted(expected)


def _check_testbench(
    report: dict[str, list[str]], name: str, *defines: str, included: tuple[str, ...] = ()
) -> None:
    assert report["tops"] == [name]
    assert set(report["sources"]) == _SOC_SOURCES | {f"{bench}.sv" for bench in included or (name,)}
    assert report["defines"] == list(defines)
    assert report["incdirs"] == []


def _check_route_outputs(reader: Catalog, refs: dict[str, Ref]) -> None:
    route = physical.PnRResult(reader.get(refs["pnr"]))
    published = reader.context(refs["pnr"])
    assert published.built_from(route, refs["rtl"])
    assert not published.built_from(route, refs["rtl"], direct=True)
    assert published.built_from(route, refs["synth"], direct=True)
    assert not published.dependencies and not published.build_inputs
    assert route.design.published_version == physical.RoutedDesign.version
    assert route.routed_netlist.name == "routed.v"
    receipt = json.loads(route.gds.read_text())
    assert receipt["tool_inputs"]["netlist"] == "netlist.v"
    assert receipt["tool_inputs"]["scan_tcl"] == "scan.tcl"
    scan = dft.ScanTcl(reader.get(refs["scan-tcl"]))
    assert json.loads(scan.scan_tcl.read_text())["tool_inputs"] == {"netlist": "netlist.v"}
    sim = dft.DftSimulation(reader.get(refs["dft-sim"]))
    vectors = json.loads(sim.vectors.read_text())
    atpg_data = route.atpg_simulation_data
    assert atpg_data is not None
    assert atpg_data.name == "atpg-sim-input.json"
    assert json.loads(atpg_data.read_text())["output"] == atpg_data.name
    assert vectors["tool_inputs"] == {
        "netlist": "routed.v",
        "atpg_simulation_data": atpg_data.name,
    }


def _check_selected_downloads(server: LocalServer, root: Path, ref: Ref) -> None:
    base = {"demo-soc--rtl", "stdlib", "irq-router", "techlib"}
    macros = {"demo-cpu--rtl", *_SRAM_NAMES}
    for target, expected in (("sim", base | macros), ("synth", base)):
        reader = Catalog(server.configure(root / f"downloads-{target}"))
        with trace_operations() as trace:
            sources = RtlSources(reader.info(ref)).sources(
                reader, target=target, resolver=PHYSICAL_RTL if target == "synth" else RtlResolver()
            )
        assert trace.recipe_downloads == len(base | macros)
        assert sorted(trace.downloaded_packages) == sorted(expected)
        assert trace.source_clones == (5 if target == "sim" else 4)
        assert trace.installs == 1
        assert {file.name for file in sources.files} >= (
            _SOC_SOURCES if target == "sim" else _SOC_PHYSICAL
        )

    deps = Catalog(server.configure(root / "selection")).context(ref).dependencies
    with trace_operations() as metadata:
        rtl = deps.topological(select=has_rtl_inputs, metadata_only=True)
        assert {item.ref.package_name for item in rtl} == (base | macros) - {"demo-soc--rtl"}
        assert {item.ref.package_name for item in rtl if is_physical_block(item)} == macros
        assert {item.ref.package_name for item in rtl if HARD_MACRO in item.tags} == {
            "demo-cpu--rtl"
        }
    assert not metadata.commands
    with trace_operations() as physical:
        packages = deps.topological(
            interface=RtlSources,
            prefetch=True,
            select=lambda item: has_rtl_inputs(item) and not is_physical_block(item),
            stop_at=is_physical_block,
        )
    assert {item.ref.package_name for item in packages} == base - {"demo-soc--rtl"}
    assert sorted(physical.downloaded_packages) == sorted(base - {"demo-soc--rtl"})
    assert physical.installs == 1


def _check_macro_handoff(reader: Catalog, cpu: dict[str, Ref], soc: dict[str, Ref]) -> None:
    rtl = RtlSources(reader.info(soc["rtl"]))
    assert is_physical_block(rtl)
    assert rtl.metadata == RtlMetadata(top="soc")
    sources = rtl.sources(reader, resolver=PHYSICAL_RTL, target="synth")
    assert {path.name for path in sources.files} == _SOC_PHYSICAL
    assert len(sources.blackboxes) == 1 + len(_SRAM_NAMES)
    assert sources.omitted_dependencies[0] == cpu["rtl"]
    assert tuple(ref.package_name for ref in sources.omitted_dependencies[1:]) == _SRAM_NAMES
    insertion = json.loads(dft.DftRtl(reader.get(soc["dft-rtl"])).rtl.read_text())
    assert insertion["tool_inputs"]["rtl_sources"] == [path.name for path in sources.files]
    assert insertion["tool_inputs"] == {
        "rtl_sources": [path.name for path in sources.files],
        "tops": ["soc"],
        "include_dirs": [],
        "vlibs": [],
        "defines": ["SOC_SYN"],
    }
    context = reader.context(soc["synth"])
    assert context.built_from(soc["synth"], cpu["pnr"])
    assert "demo-cpu--pnr" not in reader.context(soc["rtl"]).dependencies
    route = json.loads(physical.PnRResult(reader.get(soc["pnr"])).gds.read_text())
    assert route["tool_inputs"]["macro_gds"] == [
        f"{name}.gds" for name in ("demo-cpu", *_SRAM_NAMES)
    ]


def _check_backend_dependencies(reader: Catalog, refs: dict[str, Ref]) -> None:
    scripts = reader.get(Ref("backend-scripts/1.0"))
    technology = reader.get(_TECHLIB)
    _stage_inputs = (
        ("synth", "netlist.v", (refs["dft-rtl"],)),
        ("pnr", "demo-soc.gds", (refs["synth"], refs["scan-tcl"])),
    )
    for stage, filename, upstream in _stage_inputs:
        graph = resolve_published(reader, refs[stage])
        assert not graph.requirements
        context = reader.context(refs[stage])
        for item in (
            scripts.ref,
            technology.ref,
            *upstream,
            *(reader.info(Ref(f"{name}/1.0")).ref for name in (*_SRAM_NAMES, "demo-cpu--pnr")),
        ):
            assert context.built_from(refs[stage], item)

        record = reader.get(refs[stage])
        report = json.loads(record.files[filename].read_text())
        assert report["tool_inputs"]["backend_scripts"] == ["common.tcl"]
        assert report["tool_inputs"]["techlib_liberty"] == ["techlib.lib"]
        assert report["tool_inputs"]["techlib_lef"] == ["techlib.lef"]
        if stage == "pnr":
            assert report["tool_inputs"]["techlib_gds"] == ["techlib.gds"]


def _check_stage_checkouts(reader: Catalog, root: Path, refs: dict[str, Ref]) -> None:
    record = reader.get(refs["synth"], with_sources=True)
    assert record.source and record.source.is_dir()
    netlist = physical.Netlist(record)
    assert not hasattr(netlist, "sources") and netlist.netlist.is_file()

    workspace = Workspace(reader, root / "workspace/conanws.yml")
    synth = workspace.open(refs["synth"])
    route = workspace.open(refs["pnr"])
    scan = workspace.open(refs["scan-tcl"])
    assert workspace.members == {
        refs["synth"].without_revision(): synth,
        refs["pnr"].without_revision(): route,
        refs["scan-tcl"].without_revision(): scan,
    }
    assert (synth.name, route.name, scan.name) == ("synth", "pnr", "scan-tcl")
    assert synth.parent != route.parent
    assert (synth.parent / "pnr/conanfile.py").is_file()
    assert (route.parent / "synth/conanfile.py").is_file()


@pytest.mark.conan_remote
def test_stub_route_commands_and_lint_reuse_stage_recipes(
    stub_clis: dict[str, Typer],
    conan_server: LocalServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sandbox = Sandbox(conan_server, tmp_path / "sandbox")
    projects = sandbox.load_projects(
        _EXAMPLE / "projects",
        repositories=(
            "stdlib/rtl",
            "irq-router/rtl",
            "techlib",
            "cpu/rtl",
            "cpu/dft",
            "cpu/backend",
            "soc/rtl",
            "soc/dft",
            "soc/backend",
        ),
    )
    for relative in ("stdlib/rtl", "irq-router/rtl", "techlib", *_SRAM_NAMES):
        recipe = projects / relative / "conanfile.py"
        home = conan_server.configure(tmp_path / "publish" / relative)
        locked_recipe(Catalog(home), recipe, commit=relative not in _SRAM_NAMES)
        _call(stub_clis["rtl"], home, "publish", recipe)
    catalog = sandbox.catalog
    catalog.prepare(locked_recipe(catalog, projects / "backend-scripts/conanfile.py")).publish()
    cpu = _publish_route(stub_clis, conan_server, sandbox, "cpu")
    soc = _publish_route(stub_clis, conan_server, sandbox, "soc")
    tools_home = conan_server.configure(tmp_path / "rtl-tools")
    _check_lint(stub_clis, tools_home, projects, soc["synth"])
    with monkeypatch.context() as working_dir:
        working_dir.chdir(projects / "soc/rtl")
        _check_rtl_tool_inputs(stub_clis["rtl"], tools_home)
    reader = Catalog(conan_server.configure(tmp_path / "consumer"))
    _check_selected_downloads(conan_server, tmp_path, soc["rtl"])
    _check_rtl_input(reader, tmp_path / "rtl-input", cpu, stub_clis["rtl"])
    _check_macro_handoff(reader, cpu, soc)
    _check_backend_dependencies(reader, soc)
    _check_stage_checkouts(reader, tmp_path, soc)
    _check_incomplete_inputs(reader, tmp_path / "incomplete", projects / "soc")
    for stage in ("synth", "pnr"):
        lockfile = projects / f"soc/backend/{stage}/conan.lock"
        assert "demo-cpu--pnr" in lockfile.read_text()
    _check_route_outputs(reader, cpu)
    _check_route_outputs(reader, soc)
    _publish_alternative(stub_clis, projects, tools_home)
    _publish_direct_route(stub_clis, tools_home, projects / "cpu")
    _check_direct_history(reader, cpu)


def _check_incomplete_inputs(reader: Catalog, directory: Path, soc: Path) -> None:
    for stage in ("synth", "pnr"):
        recipe = directory / stage / "conanfile.py"
        recipe.parent.mkdir(parents=True)
        original = (soc / "backend" / stage / "conanfile.py").read_text()
        recipe.write_text(
            original.replace('        build.macro_pnr("demo-cpu/1.0"),', "")
            .replace('        build.memory("sram-256x32/1.0"),', "")
            .replace('        build.technology("techlib/1.0"),', "")
        )
        with pytest.raises(InvalidPackage, match="pinned packages") as exc:
            reader.prepare(locked_recipe(reader, recipe))
        for name in ("demo-cpu--pnr", "sram-256x32", "techlib"):
            assert name in str(exc.value)
        assert "via demo-soc--" in str(exc.value)
    recipe.write_text(original.replace('Netlist.own("1.0")', 'Netlist("demo-cpu--synth/1.0")'))
    with pytest.raises(InvalidPackage, match=r"same component.*demo-cpu--synth"):
        reader.prepare(locked_recipe(reader, recipe))


def _check_direct_history(reader: Catalog, cpu: dict[str, Ref]) -> None:
    direct = reader.context(Ref("demo-cpu--pnr/4.0"))
    assert direct.built_from(direct.ref, reader.info(Ref("demo-cpu--synth/4.0")).ref)
    assert not direct.built_from(direct.ref, cpu["synth"])


@pytest.mark.conan_remote
@pytest.mark.parametrize("shared_storage", [False, True])
def test_technology_recipe_publishes_packaged_or_shared_views(
    stub_clis: dict[str, Typer], conan_server: LocalServer, tmp_path: Path, *, shared_storage: bool
) -> None:
    recipe_path = tmp_path / "conanfile.py"
    gds = tmp_path / "nfs/layout.gds" if shared_storage else tmp_path / "collateral/layout.gds"
    gds.parent.mkdir()
    gds.write_text("layout.gds")
    external = "frozenset({PhysicalView.GDS})" if shared_storage else "frozenset()"
    recipe_path.write_text(f"""
from vectra_cells.recipes import PhysicalView, PhysicalViews, TechnologyLibraryRecipe


class Recipe(TechnologyLibraryRecipe):
    name = "custom-library"
    version = "1.0"
    payload = {{"vectra.timing": {{"corner": "ss"}}}}
    rtl_models = {() if shared_storage else ("cells.sv",)!r}
    views = PhysicalViews(
        liberty="collateral/timing.lib",
        lef="collateral/abstract.lef",
        gds={str(gds) if shared_storage else "collateral/layout.gds"!r},
        external={external},
    )
""")
    rtl = tmp_path / "rtl"
    rtl.mkdir()
    if shared_storage:
        (gds.parent / "cells.sv").write_text("module cells; endmodule\n")
        (gds.parent / "a_support.sv").write_text("module support; endmodule\n")
        (rtl / "sources.yaml").write_text(
            f"filesets:\n  rtl:\n    add: ['{gds.parent / 'cells.sv'}', '{gds.parent}/*.sv']\n"
            "targets: {default: {filesets: [rtl]}}\n"
        )
    else:
        (rtl / "cells.sv").write_text("module cells; endmodule\n")
    collateral = tmp_path / "collateral"
    collateral.mkdir(exist_ok=True)
    for name in ("timing.lib", "abstract.lef"):
        (collateral / name).write_text(name)

    home = conan_server.configure(tmp_path / "publisher")
    locked_recipe(Catalog(home), recipe_path)
    Catalog(home)._client.run("remote", "add", "other", "http://127.0.0.1:1")
    result = CliRunner().invoke(
        stub_clis["rtl"],
        ["--conan-home", str(home), "--remote", conan_server.remote, "publish", str(recipe_path)],
    )
    assert result.exit_code == 0, (result.output, result.exception)
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    record = reader.get(Ref("custom-library/1.0"))
    assert record.files.keys() == {
        "rtl/sources.yaml" if shared_storage else "rtl/cells.sv",
        "custom-library.lib",
        "custom-library.lef",
        "custom-library.gds",
    }
    library = physical.PhysicalData(record)
    assert library.has_interface(RtlSources)
    if shared_storage:
        assert source_list(reader, library.ref, "cells", target="synth").files == (
            gds.parent / "cells.sv",
            gds.parent / "a_support.sv",
        )
    else:
        assert source_list(reader, library.ref, "cells", target="synth").files == (
            record.files["rtl/cells.sv"],
        )
    assert library.liberty.read_text() == "timing.lib"
    assert library.lef.read_text() == "abstract.lef"
    assert library.gds.read_text() == "layout.gds"
    assert (library.gds == gds) is shared_storage
    assert library.lef != collateral / "abstract.lef"
    _check_physical_interfaces(reader, tmp_path, library.liberty, library.gds)


def _check_physical_interfaces(reader: Catalog, tmp_path: Path, liberty: Path, gds: Path) -> None:
    consumer = tmp_path / "consumer" / "conanfile.py"
    consumer.parent.mkdir()
    consumer.write_text("""from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Package

class Recipe(PackageRecipe):
    name = "consumer"
    version = "1.0"
    @classmethod
    def resolve_inputs(cls):
        yield Input("custom-library/1.0", Package, "build")
""")
    inputs = reader.prepare(locked_recipe(reader, consumer)).context.build_inputs
    assert physical.libraries(inputs, corner="ff") == ()
    assert physical.libraries(inputs, corner="ss")[0].liberty == liberty
    assert physical.layouts(inputs)[0].gds == gds


def test_stage_command_validates_the_recipe_stage(
    stub_clis: dict[str, Typer], tmp_path: Path
) -> None:
    home = str(configured_home(tmp_path / "conan"))
    recipe_path = _EXAMPLE / "projects" / "cpu" / "backend" / "synth" / "conanfile.py"
    result = CliRunner().invoke(
        stub_clis["dft"], ["--conan-home", home, "scan-tcl", str(recipe_path)]
    )
    assert result.exit_code == 1
    assert "Expected stage 'scan-tcl', got 'synth'" in result.stderr


def test_team_cli_rejects_other_teams_commands_and_lint_recipes(
    stub_clis: dict[str, Typer], tmp_path: Path
) -> None:
    home = str(configured_home(tmp_path / "conan"))
    runner = CliRunner()
    route = _EXAMPLE / "projects" / "soc" / "backend" / "pnr" / "conanfile.py"
    command = runner.invoke(stub_clis["dft"], ["pnr", str(route)])
    assert command.exit_code == 2
    lint = runner.invoke(stub_clis["dft"], ["--conan-home", home, "lint", str(route)])
    assert lint.exit_code == 1
    assert "Stage 'pnr' is not available in this CLI" in lint.stderr


def test_typed_package_rejects_missing_artifact() -> None:
    ref = Ref("demo-cpu--pnr/1.0")
    record = Record(
        ref,
        {},
        interfaces={
            "vectra.physical.routed-design": InterfaceData(version="2.0"),
            "vectra.physical.layout": InterfaceData(version="1.0"),
            "vectra.timing": InterfaceData(version="1.0"),
        },
    )
    layout = physical.PnRResult(record)
    with pytest.raises(InvalidPackage, match="does not provide gds"):
        _ = layout.gds


@pytest.mark.conan_remote
@pytest.mark.usefixtures("stub_clis")
def test_backend_package_reads_file_roles_and_nfs_links(catalog: Catalog, tmp_path: Path) -> None:
    atpg_data = tmp_path / "tool" / "result.data"
    atpg_data.parent.mkdir()
    atpg_data.write_bytes(b"simulation setup")
    nfs = tmp_path / "nfs" / "result.data"
    roles = {"gds": "gds/result.data", "atpg-simulation-data": "atpg-simulation-data/result.data"}
    files = {roles["gds"]: nfs, roles["atpg-simulation-data"]: atpg_data}
    external = frozenset({roles["gds"]})
    local = PackageInput(
        Ref("demo-cpu--pnr/1.0"),
        interfaces={
            "vectra.physical.routed-design": InterfaceData(version="2.0", artifacts=roles),
            "vectra.physical.layout": InterfaceData(version="1.0", artifacts={"gds": roles["gds"]}),
            "vectra.timing": InterfaceData(version="1.0"),
        },
        files=files,
        external_names=external,
    )
    package = physical.PnRResult(publish(catalog, FIXTURE_RECIPE, local))

    assert package.has_output("gds")
    assert package.gds == nfs
    assert package.atpg_simulation_data is not None
    assert package.atpg_simulation_data.name == atpg_data.name
    assert package.atpg_simulation_data.read_bytes() == b"simulation setup"
    assert package.files["gds/result.data"] == package.gds
    assert package.files["atpg-simulation-data/result.data"] == package.atpg_simulation_data
    summary = import_module("vectra_stub_flow.common.reports").input_summary(
        package.ref, package.files
    )
    assert summary["files"] == tuple(sorted(package.files))


def test_simulation_requires_the_selected_target(
    stub_clis: dict[str, Typer], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = configured_home(tmp_path / "conan")
    project = tmp_path / "project"
    recipe = write_rtl_recipe(project, Ref("demo.design/1.0"))
    write_files(
        project,
        {
            "sources.yaml": "filesets: {rtl: {add: [dut.sv]}}\n"
            "targets: {default: {filesets: [rtl], tops: [dut]}}\n",
            "dut.sv": "module dut; endmodule\n",
        },
    )
    locked_recipe(Catalog(home), recipe)
    monkeypatch.chdir(project)
    app = stub_clis["rtl"]
    for args in ([], ["dut"]):
        result = CliRunner().invoke(app, ["--conan-home", str(home), "simulate", *args])
        assert result.exit_code == 1
        assert "Simulation target 'sim' is not declared" in result.stderr
        assert "sources.yaml" in result.stderr and "-t" in result.stderr
    completion = CliRunner().invoke(
        app,
        [],
        prog_name="vectra-stub-rtl",
        env={
            "_VECTRA_STUB_RTL_COMPLETE": "complete_bash",
            "COMP_WORDS": "vectra-stub-rtl simulate d",
            "COMP_CWORD": "2",
        },
    )
    assert completion.exit_code == 0 and not completion.stdout.strip()
    explicit = _call(app, home, "simulate", None, "-t", "default")
    benches = explicit["testbenches"]
    assert isinstance(benches, dict) and list(benches) == ["dut"]


@pytest.mark.parametrize("tops", ["", ", tops: []", ", tops: {from: [rtl]}"])
def test_rtl_simulation_accepts_an_explicit_top_without_target_tops(
    stub_clis: dict[str, Typer], tmp_path: Path, tops: str
) -> None:
    home = configured_home(tmp_path / "conan")
    project = copytree(_EXAMPLE / "projects/stdlib/rtl", tmp_path / "stdlib")
    (project / "sources.yaml").write_text(
        f"filesets: {{rtl: {{add: [util.sv]}}}}\ntargets: {{sim: {{filesets: [rtl]{tops}}}}}\n"
    )
    recipe = project / "conanfile.py"
    locked_recipe(Catalog(home), recipe)
    args = ["--conan-home", str(home), "simulate", "--recipe", str(recipe)]
    result = CliRunner().invoke(stub_clis["rtl"], args)

    assert result.exit_code == 1
    assert "No testbench tops" in result.stderr
    explicit = _call(stub_clis["rtl"], home, "simulate", None, "--recipe", str(recipe), "util")
    assert explicit["testbenches"] == {
        "util": {
            "tops": ["util"],
            "sources": ["util.sv"],
            "single_unit": True,
            "defines": [],
            "incdirs": [],
            "vlibs": [],
        },
    }


def test_stub_flow_selects_an_eda_vendor_for_rtl_commands(
    stub_clis: dict[str, Typer], tmp_path: Path
) -> None:
    home = configured_home(tmp_path / "conan")
    project = tmp_path / "project"
    recipe = write_rtl_recipe(project, Ref("demo.vendor/1.0"))
    write_files(
        project,
        {
            "sources.yaml": """\
filesets:
  models:
    select:
      - context: eda_vendor
        cases:
          default: {add: [generic.sv]}
          cadence: {add: [cadence.sv]}
targets:
  default: {filesets: [models], tops: [core_design]}
""",
            "generic.sv": "module core_design; endmodule\n",
            "cadence.sv": "module core_design; endmodule\n",
        },
    )
    locked_recipe(Catalog(home), recipe)
    runner = CliRunner()
    options = ["--conan-home", str(home), "--eda-vendor", "cadence"]
    args = ["--recipe", str(recipe)]

    compiled = runner.invoke(
        stub_clis["rtl"], [*options, "slang", *args, "-o", str(tmp_path / "slang.yaml")]
    )
    assert compiled.exit_code == 0, (compiled.output, compiled.exception)
    report = yaml.safe_load((tmp_path / "slang.yaml").read_text())
    assert report["context"] == {"eda_vendor": "cadence"}
    assert report["output_files"] == [str(project / "cadence.sv")]

    lint = runner.invoke(stub_clis["rtl"], [*options, "lint", *args])
    assert lint.exit_code == 0, (lint.output, lint.exception)
    assert json.loads(lint.stdout)["sources"] == ["cadence.sv"]


@pytest.mark.parametrize("enabled", [False, True])
def test_rtl_flow_applies_vectra_configuration(
    stub_clis: dict[str, Typer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    enabled: bool,
) -> None:
    expected = ["types.svh", "spare.sv", "top.sv"]
    pytest.importorskip("pyslang")
    home = configured_home(tmp_path / "conan")
    project = tmp_path / "project"
    recipe = write_rtl_recipe(project, Ref("demo.configured/1.0"))
    rtl = {
        "add": ["rtl/*.sv*"] if enabled else ["rtl/types.svh", "rtl"],
        "incdirs": ["rtl/include"],
    }
    write_files(
        project,
        {
            "vectra.yaml": yaml.safe_dump(
                {
                    "log_level": "debug",
                }
            ),
            "sources.yaml": yaml.safe_dump(
                {
                    "sort_packages": enabled,
                    "filesets": {"rtl": rtl},
                    "targets": {"synth": {"filesets": ["rtl"], "tops": ["top"]}},
                }
            ),
            "rtl/top.sv": (
                'module top;\nimport types_pkg::*;\n`include "body.svh"\nword_t value;\nendmodule\n'
            ),
            "rtl/spare.sv": "module spare; endmodule\n",
            "rtl/types.svh": "package types_pkg; typedef logic word_t; endpackage\n",
            "rtl/include/body.svh": "logic internal_signal;\n",
        },
    )
    locked_recipe(Catalog(home), recipe)
    monkeypatch.chdir(project)
    flags = ["--conan-home", str(home)]
    args = ["--recipe", str(recipe), "-t", "synth"]

    result = CliRunner().invoke(stub_clis["rtl"], [*flags, "lint", *args])

    assert result.exit_code == 0, (result.output, result.exception)
    assert "RTL build context for" in result.stderr
    assert "Running PySlang" not in result.stderr
    assert json.loads(result.stdout)["sources"] == expected

    result = CliRunner().invoke(
        stub_clis["rtl"],
        [*flags, "--config", str(project / "vectra.yaml"), "--log-level", "quiet", "lint", *args],
    )
    assert result.exit_code == 0, (result.output, result.exception)
    assert "RTL build context for" not in result.stderr
    assert json.loads(result.stdout)["sources"] == expected

    result = CliRunner().invoke(stub_clis["rtl"], [*flags, "simulate", *args])
    assert result.exit_code == 0, (result.output, result.exception)
    assert json.loads(result.stdout)["testbenches"]["top"]["sources"] == expected


@pytest.mark.parametrize("command", ["lint", "simulate"])
def test_flow_leaves_compiler_diagnostics_to_the_tool(
    stub_clis: dict[str, Typer], tmp_path: Path, command: str
) -> None:
    pytest.importorskip("pyslang")
    home = configured_home(tmp_path / "conan")
    recipe = materialize("unit-import", tmp_path / "project")
    locked_recipe(Catalog(home), recipe)
    config = tmp_path / "settings.yaml"
    config.write_text("{}")
    set_options(recipe.parent, sort_packages=False)
    args = [
        "--conan-home",
        str(home),
        "--config",
        str(config),
        command,
        "--recipe",
        str(recipe),
        "-t",
        "called",
    ]

    result = CliRunner().invoke(stub_clis["rtl"], args)

    assert result.exit_code == 0, (result.output, result.exception)
    assert result.stdout
    assert "SIZE" not in result.stderr


def test_separate_check_reports_errors_while_lint_receives_sorted_inputs(
    stub_clis: dict[str, Typer], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = configured_home(tmp_path / "conan")
    project = tmp_path / "project"
    recipe = materialize("unit-import", project)
    locked_recipe(Catalog(home), recipe)
    monkeypatch.chdir(project)
    args = ["--conan-home", str(home), "lint", "-t", "called"]

    result = CliRunner().invoke(stub_clis["rtl"], args)

    assert result.exit_code == 0, (result.stderr, result.exception)
    assert "SIZE" not in result.stderr
    files = json.loads(result.stdout)["sources"]
    assert files.index("z_pkg.sv") < files.index("wildcard.sv")
    args[2] = "slang"
    checked = CliRunner().invoke(stub_clis["rtl"], args)
    assert checked.exit_code == 1
    assert "a_top.sv" in checked.stderr and "SIZE" in checked.stderr
    assert not checked.stdout


@pytest.mark.parametrize("enabled", [False, True])
def test_explicit_report_compiles_an_ordered_list_once(
    enabled: bool, stub_clis: dict[str, Typer], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("pyslang")
    home = configured_home(tmp_path / "conan")
    project = tmp_path / "project"
    recipe = materialize("scoped-port", project)
    locked_recipe(Catalog(home), recipe)
    monkeypatch.chdir(project)
    write_files(
        project,
        {"vectra.yaml": "log_level: debug\n"},
    )
    set_options(project, sort_packages=enabled)
    args = ["--conan-home", str(home), "slang", "-t", "explicit"]

    result = CliRunner().invoke(stub_clis["rtl"], args)

    assert result.exit_code == 0, (result.output, result.exception)
    assert "Single-unit compilation passed" in result.stdout
    assert result.stderr.count("Running PySlang") == 1

    set_options(project, single_unit=False)
    checked = CliRunner().invoke(stub_clis["rtl"], args)
    assert checked.exit_code == 0, checked.output
    assert "Multi-unit compilation passed" in checked.stdout
    # The unit target imports word_t at compilation-unit scope in a separate file.
    args[-1] = "unit"
    missing = CliRunner().invoke(stub_clis["rtl"], args)
    assert missing.exit_code == 1
    assert "Multi-unit compilation failed" in missing.stderr and "word_t" in missing.stderr


def test_foldable_debug_log_preserves_failure_and_resets_indentation(
    stub_clis: dict[str, Typer], tmp_path: Path
) -> None:
    pytest.importorskip("pyslang")
    home = configured_home(tmp_path / "conan")
    recipe = materialize("macro-cycle", tmp_path / "project")
    locked_recipe(Catalog(home), recipe)
    config = tmp_path / "vectra.yaml"
    config.write_text("{}")
    log = tmp_path / "vectra.log"
    args = [
        "--conan-home",
        str(home),
        "--config",
        str(config),
        "--log-level",
        "debug",
        "--log-file",
        str(log),
        "slang",
        "-o",
        str(tmp_path / "slang.yaml"),
        "--recipe",
        str(recipe),
        "-t",
        "synth",
    ]
    runner = CliRunner()
    result = runner.invoke(stub_clis["rtl"], args, env={"CONAN_LOG_LEVEL": "quiet"})

    assert result.exit_code == 1, (result.output, result.exception)
    assert result.stdout == ""
    text = log.read_text(encoding="utf-8")
    assert text == result.stderr
    assert "\nvectra: slang start" in "\n" + text
    assert "\nvectra: Resolve RTL components for fixture.macro-cycle" in text
    assert "\n    RTL inputs for fixture.macro-cycle" in text
    assert "\n        Resolving File Set 'rtl'" in text
    assert text.count("Running PySlang") == 1
    assert "    vectra:" not in text
    assert recipe.with_name("sources.yaml").as_uri() in text
    assert "leaf.sv#L3,12 DiagCode(UnknownDirective)" in text
    assert "slang finished" in text
    assert "\nError:" in text
    assert all(term in text for term in ("ADDR_WIDTH", "leaf.sv", "top.sv"))

    again = runner.invoke(stub_clis["rtl"], args, env={"CONAN_LOG_LEVEL": "quiet"})
    assert "\nvectra: slang start" in "\n" + again.stderr
    assert log.read_text(encoding="utf-8") == text + again.stderr


def test_log_file_links_escape_rtl_paths_and_stay_out_of_yaml(
    stub_clis: dict[str, Typer], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("pyslang")
    home = configured_home(tmp_path / "conan")
    recipe = materialize("unit-import", tmp_path / "блок #1 %")
    locked_recipe(Catalog(home), recipe)
    monkeypatch.chdir(recipe.parent)
    monkeypatch.setenv("CONAN_LOG_LEVEL", "quiet")
    Path("vectra.yaml").write_text("log_level: debug\n")
    args = ["--conan-home", str(home), "slang", "-t", "prepared"]
    runner = CliRunner()
    saved = runner.invoke(stub_clis["rtl"], ["--log-file", "vectra.log", *args])
    plain = runner.invoke(stub_clis["rtl"], args)

    assert saved.exit_code == plain.exit_code == 0, (saved.exception, plain.exception)
    assert saved.stdout == plain.stdout
    assert "file://" not in Path(".vectra/reports/slang.yaml").read_text()
    assert "file://" not in plain.stderr
    assert "wildcard.sv:1" in plain.stderr
    text = Path("vectra.log").read_text(encoding="utf-8")
    assert f"{(recipe.parent / 'z_pkg.sv').as_uri()}#L1" in text
    assert f"{recipe.with_name('wildcard.sv').as_uri()}#L1" in text


@pytest.mark.parametrize(
    ("command", "level"),
    [
        ("lint", "warning"),
        ("simulate", "status"),
        ("lint", "quiet"),
    ],
)
def test_generation_defers_macro_checks_to_tools(
    stub_clis: dict[str, Typer], tmp_path: Path, command: str, level: str | None
) -> None:
    home = configured_home(tmp_path / "conan")
    root = tmp_path / "project"
    recipe = write_rtl_recipe(root, Ref("demo.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": (
                "filesets: {rtl: {add: ['*.sv']}}\n"
                "targets: {default: {filesets: [rtl], tops: [top]}}\n"
            ),
            "cfg.sv": "`define WIDTH 4\n",
            "top.sv": "module top; import words::*; endmodule\n",
            "words.sv": "package words; typedef logic [`WIDTH-1:0] word_t; endpackage\n",
        },
    )
    locked_recipe(Catalog(home), recipe)
    log = tmp_path / "run.log"
    flags = [] if level is None else ["--log-level", level]
    result = CliRunner().invoke(
        stub_clis["rtl"],
        [
            "--conan-home",
            str(home),
            "--log-file",
            str(log),
            *flags,
            command,
            "--recipe",
            str(recipe),
            "-t",
            "default",
        ],
        env={"CONAN_LOG_LEVEL": "quiet"},
    )
    assert result.exit_code == 0, result.output
    assert yaml.safe_load(result.stdout)
    assert result.stderr == log.read_text()
    assert "Running PySlang" not in result.stderr
    assert "WIDTH" not in result.stderr


def _publish_alternative(apps: dict[str, Typer], projects: Path, home: Path) -> None:
    for team, command, folder in (
        ("dft", "dft-rtl", "dft/dft-rtl-alt"),
        ("be", "synth", "backend/synth-alt"),
        ("dft", "scan-tcl", "dft/scan-tcl-alt"),
        ("be", "pnr", "backend/pnr-alt"),
    ):
        recipe = projects / "cpu" / folder / "conanfile.py"
        _commit_stage_lock(apps[team], home, recipe)
        _call(apps[team], home, command, recipe, "--publish")


def _publish_direct_route(stub_clis: dict[str, Typer], home: Path, cpu: Path) -> None:
    for team, command, folder in (
        ("be", "synth", "backend/synth-rtl"),
        ("be", "pnr", "backend/pnr-rtl"),
    ):
        recipe = cpu / folder / "conanfile.py"
        _commit_stage_lock(stub_clis[team], home, recipe)
        _call(stub_clis[team], home, command, recipe, "--publish")


@pytest.mark.conan_remote
@pytest.mark.usefixtures("stub_clis")
def test_generated_rtl_only_runs_explicitly(catalog: Catalog, tmp_path: Path) -> None:
    from vectra_rtl import source_list

    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra_stub_flow.rtl.generated import GeneratedRtlRecipe

class Generated(GeneratedRtlRecipe):
    name = "generated-macro"
    version = "1.0"
""")
    rtl = tmp_path / "rtl"
    rtl.mkdir()
    (rtl / "sources.yaml").write_text(
        "filesets: {rtl: {add: [register.sv]}}\n"
        "targets: {synth: {filesets: [rtl], tops: [register]}}\n"
    )
    recipe = locked_recipe(catalog, path)
    width = tmp_path / "width.txt"
    width.write_text("8")
    execution = catalog.prepare(recipe, expected=Context)
    with pytest.raises(InvalidPackage, match="prepared result"):
        execution.publish()
    with pytest.raises(InvalidPackage, match=r"register\.sv"):
        execution.publish(Result({}))
    result = execution.run()
    assert isinstance(result, Result)
    width.write_text("invalid if run twice")
    release = execution.publish(result)
    assert set(release.file_names) == {"rtl/sources.yaml", "rtl/register.sv"}
    (generated,) = source_list(catalog, release.ref, target="synth").files
    assert "logic [7:0] d" in generated.read_text()


@pytest.mark.usefixtures("stub_clis")
def test_pnr_rejects_unrelated_scan_tcl(catalog: Catalog, tmp_path: Path) -> None:
    for name, module, reader, role in (
        ("logic", "physical", "Netlist", "netlist"),
        ("script", "dft", "ScanTcl", "scan-tcl"),
    ):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "output").write_text(name)
        path = directory / "conanfile.py"
        path.write_text(f"""from vectra.api.recipes import PackageRecipe
from vectra_{module} import {reader}

class Input(PackageRecipe):
    name = "{name}"
    version = "1.0"
    result = {reader}
    artifacts = {{"{role}": "output"}}
""")
        catalog.prepare(locked_recipe(catalog, path)).publish()

    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra_stub_flow import HardMacro

from vectra_stub_flow.inputs import Netlist, ScanTcl

class Layout(HardMacro.PnRRecipe):
    name = "layout"
    version = "1.0"
    inputs = (Netlist("logic/1.0"), ScanTcl("script/1.0"))
""")
    recipe = locked_recipe(catalog, path)
    with pytest.raises(InvalidPackage, match=r"script/1\.0.*does not depend on logic/1\.0"):
        catalog.prepare(recipe)


def test_development_rtl_stays_out_of_compilation(
    stub_clis: dict[str, Typer], catalog: Catalog, tmp_path: Path
) -> None:
    from vectra_rtl.context import RtlContext

    tools = tmp_path / "tools"
    path = write_rtl_recipe(tools, Ref("probe/1.0"))
    manifest = "filesets: {rtl: {add: ['*.sv']}}\ntargets: {default: {filesets: [rtl]}}\n"
    (tools / "sources.yaml").write_text(manifest)
    (tools / "probe.sv").write_text("module probe; endmodule")
    git_upstream(git_repository(tools), tmp_path / "origin.git")
    catalog.prepare(locked_recipe(catalog, path, commit=True)).publish()

    design = tmp_path / "design"
    path = write_rtl_recipe(
        design,
        Ref("chip/1.0"),
        """
    @classmethod
    def resolve_inputs(cls):
        from vectra.api.recipes import Input
        from vectra_rtl import RtlSources
        yield Input("probe/1.0", RtlSources, "dev")
""",
    )
    (design / "sources.yaml").write_text(manifest)
    (design / "chip.sv").write_text("module chip; endmodule")
    app = stub_clis["rtl"]
    home = tmp_path / "conan-home"
    _lock_development(app, home, path)
    for flags in ([], ["--dev"]):
        result = CliRunner().invoke(
            app, ["--conan-home", str(home), "tree", "--recipe", str(path), *flags]
        )
        assert result.exit_code == 0, result.output
        assert ("probe/1.0" in result.stdout) == bool(flags)

    ctx = catalog.prepare(catalog.read_recipe(path), expected=RtlContext, dev=True).context
    assert ctx.dev_inputs.one(RtlSources).ref.package_name == "probe"
    assert [file.name for file in ctx.sources(target="default").files] == ["chip.sv"]


@pytest.mark.conan_remote
@pytest.mark.usefixtures("stub_clis")
def test_mismatched_macro_views_rejected_before_publication(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    cpu = env.publish(env.package(Ref("cpu--rtl/1.0"), sources={"sources.yaml": "{}"}))
    env.publish(env.package(Ref("cpu--rtl/2.0"), sources={"sources.yaml": "{}"}))
    layout = env.package(Ref("cpu--pnr/1.0"), files={"liberty": "lib", "lef": "lef"})
    layout.interfaces = {
        "vectra.physical.routed-design": InterfaceData(version="2.1"),
        "vectra.physical.layout": InterfaceData(version="1.0"),
        "vectra.timing": InterfaceData(version="1.0"),
    }
    previous = BuildInput(
        ref=cpu.ref, package_id=env.catalog.resolve(cpu.ref).package_id(cpu.ref), direct=True
    )
    publish(env.catalog, FIXTURE_RECIPE, layout, history=History(build_inputs=(previous,)))
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Macro

class Recipe(HardMacro.RtlRecipe):
    name = "soc--rtl"
    version = "1.0"
    inputs = (Macro("cpu", rtl="2.0", pnr="1.0"),)
""")
    (tmp_path / "sources.yaml").write_text("targets: {synth: {tops: [soc]}}")
    recipe = locked_recipe(env.catalog, path)
    with trace_operations() as trace:
        for dev in (False, True):
            with pytest.raises(
                InvalidPackage, match=r"cpu--pnr/1.0 was not built from cpu--rtl/2.0"
            ):
                env.catalog.prepare(recipe, dev=dev)
        with pytest.raises(InvalidPackage, match=r"cpu--pnr/1.0 was not built from cpu--rtl/2.0"):
            source_list(env.catalog, recipe, target="synth")
    assert trace.installs == trace.package_downloads == 0


@pytest.mark.conan_remote
@pytest.mark.usefixtures("stub_clis")
@pytest.mark.parametrize("library_rtl_version", ["1.0", "2.0"])
def test_dft_design_is_independent_of_model_inputs(
    conan_server: LocalServer, tmp_path: Path, library_rtl_version: str
) -> None:
    env = Sandbox(conan_server, tmp_path / "producer")
    design = env.publish(env.package(Ref("cpu--rtl/1.0"), sources={"sources.yaml": "{}"}))
    for name in ("library", "memory"):
        item = env.package(Ref(f"{name}/1.0"), files={"view.lef": name})
        item.tags = ("vendor.sram",) if name == "memory" else ()
        item.interfaces = {
            "vectra.physical.layout": InterfaceData(version="1.0", artifacts={"lef": "view.lef"}),
            "vectra.timing": InterfaceData(version="1.0"),
            "vectra.rtl": InterfaceData(
                version=library_rtl_version, metadata={"rtl_kind": "models"}
            ),
        }
        env.publish(item)

    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Rtl, build
class Recipe(HardMacro.DftInsertionRecipe):
    name = "cpu--dft-rtl"
    version = "1.0"
    inputs = (Rtl.own("1.0"), build.technology("library/1.0"), build.memory("memory/1.0"))
""")
    reader = env.new_catalog()
    recipe = locked_recipe(reader, path)
    dft_context = import_module("vectra_stub_flow.dft.stages").DftInsertionContext
    with trace_operations() as trace:
        ctx = reader.prepare(recipe, expected=dft_context).context
        assert ctx.design.ref == design.ref
        assert tuple(ctx.build_inputs.group("technology")) == ("library",)
        assert tuple(ctx.build_inputs.group("memories")) == ("memory",)
        assert trace.package_downloads == trace.source_clones == 0
        assert ctx.physical.lef.libraries[0].read_text() == "library"
        assert ctx.physical.lef.macros[0].read_text() == "memory"
        assert sorted(trace.downloaded_packages) == ["library", "memory"]


@pytest.mark.conan_remote
@pytest.mark.usefixtures("stub_clis")
def test_synthesis_honors_the_selected_interface_on_a_dual_release(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    from vectra_stub_flow.be.stages import SynthesisContext

    env = Sandbox(conan_server, tmp_path / "producer")
    item = env.package(
        Ref("chip--both/1.0"),
        files={"rtl/original.sv": "module chip; endmodule", "scan.sv": "module scan; endmodule"},
    )
    item.interfaces = {
        RtlSources.id: InterfaceData(version="1.0"),
        dft.DftRtl.id: InterfaceData(version="1.0", artifacts={"dft-rtl": "scan.sv"}),
    }
    env.publish(item)
    path = tmp_path / "conanfile.py"
    reader = env.new_catalog()
    for role, expected in (("Rtl", "original.sv"), ("DftRtl", "scan.sv")):
        path.write_text(f"""from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import {role}

class Recipe(HardMacro.SynthesisRecipe):
    name = "chip--synth"
    version = "1.0"
    inputs = ({role}("chip--both/1.0"),)
""")
        recipe = locked_recipe(reader, path)
        ctx = reader.prepare(recipe, expected=SynthesisContext).context
        sources = ctx.rtl_sources
        assert [file.name for file in sources.files] == [expected]
        with trace_operations() as repeat:
            assert ctx.rtl_sources is sources
            assert ctx.synthesis_inputs.sources is sources
            assert ctx.synthesis_inputs is ctx.synthesis_inputs
            assert not repeat.commands


@pytest.mark.conan_remote
def test_design_group_validation_precedes_download(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "producer")
    for name in ("rtl", "other"):
        item = env.package(Ref(f"chip--{name}/1.0"), files={"scan.sv": "module scan; endmodule"})
        item.interfaces = {
            RtlSources.id: InterfaceData(version="1.0"),
            dft.DftRtl.id: InterfaceData(version="1.0", artifacts={"dft-rtl": "scan.sv"}),
        }
        env.publish(item)

    reader = env.new_catalog()
    path = tmp_path / "conanfile.py"
    for inputs, message in (
        ("", "exactly one input.*none"),
        ('Rtl.own("1.0"), Rtl("chip--other/1.0")', "exactly one input.*chip--rtl.*chip--other"),
        ('Rtl.own("1.0"),', "No RTL provider"),
        ('DftRtl("chip--other/1.0"),', "requires original RTL"),
    ):
        path.write_text(f"""from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Rtl, DftRtl
class Recipe(HardMacro.DftInsertionRecipe):
    name = "chip--dft-rtl"
    version = "1.0"
    inputs = ({inputs})
""")
        recipe = locked_recipe(reader, path)
        with trace_operations() as trace, pytest.raises(InvalidPackage, match=message):
            reader.prepare(recipe)
        assert trace.package_downloads == trace.source_clones == 0


@pytest.mark.conan_remote
def test_custom_input_composes_with_stub_roles(conan_server: LocalServer, tmp_path: Path) -> None:
    from examples.constraints import Constraints

    env = Sandbox(conan_server, tmp_path / "registry")
    env.publish(env.package(Ref("cpu--rtl/1.0"), sources={"sources.yaml": "{}"}))
    sdc = env.package(Ref("cpu-sdc/1.0"), files={"constraints.sdc": "create_clock"})
    sdc.interfaces = {
        Constraints.id: InterfaceData(
            version="1.0", artifacts={"constraints.sdc": "constraints.sdc"}
        )
    }
    env.publish(sdc)
    path = tmp_path / "conanfile.py"
    path.write_text("""from examples.constraints import constraints
from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Rtl

class Recipe(HardMacro.SynthesisRecipe):
    name = "cpu--synth"
    version = "1.0"
    inputs = (Rtl.own("1.0"), constraints("cpu-sdc/1.0"))
""")
    reader = env.new_catalog()
    recipe = locked_recipe(reader, path)
    rtl, extra = recipe.resolve_inputs()
    assert rtl.inherit_pins and not extra.inherit_pins
    with trace_operations() as trace:
        ctx = reader.prepare(recipe).context
        assert tuple(ctx.build_inputs) == ("cpu--rtl", "cpu-sdc")
        assert trace.package_downloads == 0
        assert ctx.build_inputs.one(Constraints).sdc.read_text() == "create_clock"
        assert trace.downloaded_packages == ("cpu-sdc",)
        assert trace.source_clones == 0


def test_stub_extension_inputs_preserve_flow_roles() -> None:
    from vectra_stub_flow import HardMacro

    from vectra.api.recipes import Input

    probe = Input("probe/1.0", RtlSources, "dev", group="probe")

    class WithProbe(HardMacro.RtlRecipe):
        inputs = (probe,)

    assert tuple(WithProbe.resolve_inputs()) == (probe,)
    for base in (HardMacro.RtlRecipe, HardMacro.SynthesisRecipe):
        design = Input("probe/1.0", RtlSources, "build", group="design")
        with pytest.raises(InvalidPackage, match=r"design.*reserved"):
            type("Bad", (base,), {"inputs": (design,)})
