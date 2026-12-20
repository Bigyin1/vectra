"""Exercise the separate stage CLI with Git sources and a real local registry."""

from __future__ import annotations

import json
from http import HTTPStatus
from importlib import import_module
from pathlib import Path
from shlex import join
from shutil import copytree, ignore_patterns, which
from unittest.mock import PropertyMock, patch

import pytest
import yaml  # type: ignore[import-untyped]
from conan.api.subapi.workspace import WorkspaceAPI  # type: ignore[import-untyped]
from requests import PreparedRequest, Response, Session
from rich.text import Text
from typer import Typer
from typer.testing import CliRunner
from vectra_rtl import RtlMetadata, RtlPackage, source_list
from vectra_rtl.context import RtlContext
from vectra_rtl.recipes import RtlRecipe

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_git import (
    commit_lockfile,
    git_commit,
    git_repository,
    git_root,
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
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.records import Record, Ref
from vectra.api.runtime import StageContext
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home

_EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "stub-flow"
_TECHLIB = Ref("techlib/1.0")
_SRAM_NAMES = ("sram-256x32", "sram-512x64")
_SOC_PHYSICAL = {"util.sv", "irq_router.sv", "stdcells.sv", "soc.sv"}
_SOC_SOURCES = _SOC_PHYSICAL | {"cpu.sv", "sram_256x32.sv", "sram_512x64.sv"}


@pytest.fixture
def stub_clis(monkeypatch: pytest.MonkeyPatch) -> dict[str, Typer]:
    monkeypatch.syspath_prepend(str(_EXAMPLE / "src"))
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
        (["icarus", "soc_"], ["soc_tb", "soc_trace_tb"]),
        (["verilator", "-t", "lint", "s"], ["soc"]),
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
def test_hard_macro_recipes_share_stage_identifiers(tmp_path: Path) -> None:
    hard_macro = import_module("vectra_stub_flow").HardMacro
    catalog = Catalog(configured_home(tmp_path / "conan"))
    soc = _EXAMPLE / "projects/soc"
    primary = catalog.read_recipe(soc / "rtl/conanfile.py")
    assert isinstance(primary, hard_macro.RtlRecipe)
    assert primary.component_kind == "hard-macro"
    assert primary.is_primary and primary.stage is hard_macro.RTL

    recipe = catalog.read_recipe(soc / "backend/pnr/conanfile.py")
    assert isinstance(recipe, hard_macro.StageRecipe)
    assert primary.component_type is recipe.component_type is hard_macro.component
    assert recipe.stage is primary.component_type.final is hard_macro.PnR
    assert not recipe.is_primary
    with pytest.raises(InvalidPackage, match="Only a primary"):
        recipe.lock_components(catalog)
    synth, scan_tcl = recipe.upstream
    assert synth is hard_macro.Synthesis
    assert scan_tcl is hard_macro.ScanTcl
    assert recipe.upstream_refs[synth.name] == Ref("demo-soc-synth/1.0")
    assert recipe.upstream_refs[scan_tcl.name] == Ref("demo-soc-scan-tcl/1.0")
    assert recipe.version == "1.0"
    assert recipe._package_ref == Ref("demo-soc-pnr/1.0")
    assert recipe._package_payload() is None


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
    recipe = write_rtl_recipe(
        top, Ref("demo.top/1.0"), f"    requires_packages = {requirements!r}\n"
    )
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
        name = f"demo-{component}"
        assert ref.package_name == (name if team == "rtl" else f"{name}-{command}")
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
    route = import_module("vectra_stub_flow.be.stages").PnR
    backend = import_module("vectra_stub_flow.be.packages")
    missing_file = recipe.parent / "missing.gds"
    results = (
        (
            {backend.BackendOutput.LEF: Path("soc.lef")},
            "Stage 'pnr' is missing outputs: gds, liberty, routed-netlist",
        ),
        (
            dict.fromkeys(route.result.required_outputs, missing_file),
            f"is not a regular file: {missing_file}",
        ),
    )
    for outputs, expected in results:
        for flags in ([], ["--publish"]):
            with (
                patch.object(
                    route.context,
                    "write_outputs",
                    side_effect=lambda paths, expected=outputs, **_kw: (
                        paths.clear(),
                        paths.update(expected),
                    ),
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
                primary=True,
                schema_version="1.0",
                payload={"rtl_kind": "soft-ip"},
            ),
        )

    dependency("demo.good")
    broken = dependency("demo.broken")
    recipe = write_rtl_recipe(
        tmp_path / "consumer",
        Ref("demo.top/1.0"),
        '    requires_packages = ("demo.good/1.0", "demo.broken/1.0")\n',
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
        f"    component_kind = {kind!r}\n",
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
        assert record["payload"]["rtl"] == {"top": "top"}


@pytest.mark.conan_remote
@pytest.mark.parametrize("failure", ["export-pkg", "upload"])
def test_rtl_publish_reports_native_conan_errors_in_quiet_mode(
    stub_clis: dict[str, Typer], conan_server: LocalServer, tmp_path: Path, failure: str
) -> None:
    home = conan_server.configure(tmp_path / "conan")
    fields = (
        '    def package(self):\n        raise ValueError("Package hook rejected the artifact")\n'
        if failure == "export-pkg"
        else ""
    )
    recipe = write_rtl_recipe(tmp_path / "project", Ref("demo.report/1.0"), fields)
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

    with patch.object(Session, "send", autospec=True, side_effect=reject_upload):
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


def _check_lint(apps: dict[str, Typer], home: Path, projects: Path, synth: Ref) -> None:
    reader = Catalog(home)
    rtl_recipe_path = projects / "soc/rtl/conanfile.py"
    before_lint = registry_refs(reader)
    with trace_operations() as trace:
        synth_lint = _call(apps["be"], home, "lint", projects / "soc/backend/synth/conanfile.py")
    assert trace.source_clones == 0
    for component in ("stdlib", "irq-router"):
        package = reader.info(Ref(f"{component}/1.0"))
        assert RtlPackage(package).component_kind == "soft-ip"
        assert package.stage is None and package.is_primary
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
    _assert_source_names(physical, _SOC_PHYSICAL)
    assert physical["defines"] == ["SOC_FPGA"]
    macro_files = physical["macro_files"]
    assert isinstance(macro_files, list)
    assert set(macro_files) == {
        f"{component}.{extension}"
        for component in ("demo-cpu", *_SRAM_NAMES)
        for extension in ("lef", "lib")
    }
    upstream = synth_lint["upstream"]
    assert isinstance(upstream, dict)
    assert "dft.sv" in upstream["dft-rtl"]["files"]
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


def _check_macro_views(report: dict[str, object], extensions: tuple[str, ...]) -> None:
    macros = report["macros"]
    assert isinstance(macros, dict)
    assert set(macros) == {"demo-cpu", *_SRAM_NAMES}
    for name, macro in macros.items():
        assert macro["files"] == sorted(f"{name}.{extension}" for extension in extensions)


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
    backend = import_module("vectra_stub_flow.be.packages")
    dft = import_module("vectra_stub_flow.dft.packages")
    route = backend.BackendResultPackage(reader.get(refs["pnr"]))
    assert route.primary_ref == refs["rtl"]
    assert route.stage == "pnr"
    assert route.routed_netlist.name == "routed.v"
    receipt = json.loads(route.gds.read_text())
    assert receipt["tool_inputs"]["netlist"] == "netlist.v"
    assert receipt["tool_inputs"]["scan_tcl"] == "scan.tcl"
    scan = dft.ScanTclPackage(reader.get(refs["scan-tcl"]))
    assert json.loads(scan.scan_tcl.read_text())["tool_inputs"] == {"netlist": "netlist.v"}
    sim = dft.DftSimulationPackage(reader.get(refs["dft-sim"]))
    vectors = json.loads(sim.vectors.read_text())
    atpg_data = route.atpg_simulation_data
    assert atpg_data.name == "atpg-sim-input.json"
    assert json.loads(atpg_data.read_text())["output"] == atpg_data.name
    assert vectors["tool_inputs"] == {
        "netlist": "routed.v",
        "atpg_simulation_data": atpg_data.name,
    }


def _check_macro_handoff(reader: Catalog, cpu: dict[str, Ref], soc: dict[str, Ref]) -> None:
    backend = import_module("vectra_stub_flow.be.packages")
    dft = import_module("vectra_stub_flow.dft.packages")
    rtl = RtlPackage(reader.info(soc["rtl"]))
    assert rtl.component_kind == "hard-macro"
    assert rtl.metadata == RtlMetadata(top="soc")
    sources = rtl.sources(reader, exclude_macros=True, target="synth")
    assert {path.name for path in sources.files} == _SOC_PHYSICAL
    assert all(reader.info(ref).is_primary for ref in sources.macros)
    assert sources.macro_inputs[cpu["rtl"]].kind == "hard-macro"
    assert all(sources.macro_inputs[ref].kind == "compiled-memory" for ref in sources.macros[1:])
    assert sources.macros[0] == cpu["rtl"]
    assert tuple(ref.package_name for ref in sources.macros[1:]) == _SRAM_NAMES
    insertion = json.loads(dft.DftRtlPackage(reader.get(soc["dft-rtl"])).rtl.read_text())
    assert insertion["tool_inputs"]["rtl_sources"] == [path.name for path in sources.files]
    assert insertion["tool_inputs"] == {
        "rtl_sources": [path.name for path in sources.files],
        "tops": ["soc"],
        "include_dirs": [],
        "vlibs": [],
        "defines": ["SOC_SYN"],
    }
    branch = reader.info(soc["synth"])._metadata.selected_stages
    assert reader.info(soc["pnr"])._metadata.selected_stages == branch
    context = reader.context(soc["rtl"])
    layouts = import_module("vectra_stub_flow.components.physical").PhysicalInputs(context).macros
    assert context._selected_stages == branch
    synth = import_module("vectra_stub_flow").HardMacro.Synthesis
    assert context.components["demo-cpu"].result(synth).ref == cpu["synth"]
    assert isinstance(layouts[0], backend.BackendResultPackage)
    assert context.components["demo-cpu"].result() is layouts[0]
    assert tuple(layout.ref for layout in layouts) == (cpu["pnr"], *sources.macros[1:])
    route = json.loads(backend.BackendResultPackage(reader.get(soc["pnr"])).gds.read_text())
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
        assert set(graph.requirements) == {scripts.ref, *upstream}
        rtl_dependencies = graph.dependencies(refs["rtl"])
        assert technology.ref in {dependency.ref for dependency in rtl_dependencies}

        record = reader.get(refs[stage])
        report = json.loads(record.files[filename].read_text())
        assert record.primary_ref == refs["rtl"]
        assert report["tool_inputs"]["backend_scripts"] == ["common.tcl"]
        assert report["tool_inputs"]["techlib_liberty"] == ["techlib.lib"]
        assert report["tool_inputs"]["techlib_lef"] == ["techlib.lef"]
        if stage == "pnr":
            assert report["tool_inputs"]["techlib_gds"] == ["techlib.gds"]


def _check_stage_checkouts(reader: Catalog, root: Path, refs: dict[str, Ref]) -> None:
    record = reader.get(refs["synth"], with_sources=True)
    assert record.source and record.source.is_dir()
    netlist = import_module("vectra_stub_flow.be.packages").NetlistPackage(record)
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


def _check_component_lock(reader: Catalog, projects: Path, rtl_ref: Ref) -> None:
    packages = import_module("vectra_stub_flow.packages")
    lockfile = json.loads((projects / "soc/rtl/conan.lock").read_text())
    locked = {Ref(reference.partition("%")[0]) for reference in lockfile["requires"]}
    context = reader.context(rtl_ref)
    technology = context.components["techlib"].result()
    assert isinstance(technology, packages.TechnologyLibrary)
    assert technology.ref == reader.info(_TECHLIB).ref
    assert technology.ref in locked
    assert technology.liberty.name == "techlib.lib"
    assert context.components["techlib"].selected_stages == {"technology"}
    assert tuple(
        path.name
        for path in source_list(reader, technology.ref, "demo_inverter", target="synth").files
    ) == ("stdcells.sv",)

    for name in _SRAM_NAMES:
        memory = context.components[name].result()
        assert isinstance(memory, packages.CompiledMemoryPackage)
        assert memory.ref in locked
        assert reader.info(memory.ref).primary_ref == memory.ref
        top = memory.ref.package_name.replace("-", "_")
        assert memory.component_kind == "compiled-memory"
        assert memory.metadata == RtlMetadata(top=top)
        assert tuple(path.name for path in memory.sources(reader, target="synth").files) == (
            "stdcells.sv",
            f"{top}.sv",
        )
        assert memory.gds.name == f"{memory.ref.package_name}.gds"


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
    locked_recipe(catalog, projects / "backend-scripts/conanfile.py").publish(catalog)
    cpu = _publish_route(stub_clis, conan_server, sandbox, "cpu")
    soc = _publish_route(stub_clis, conan_server, sandbox, "soc")
    tools_home = conan_server.configure(tmp_path / "rtl-tools")
    _check_lint(stub_clis, tools_home, projects, soc["synth"])
    with monkeypatch.context() as working_dir:
        working_dir.chdir(projects / "soc/rtl")
        _check_rtl_tool_inputs(stub_clis["rtl"], tools_home)
    reader = Catalog(conan_server.configure(tmp_path / "consumer"))
    _check_macro_handoff(reader, cpu, soc)
    _check_backend_dependencies(reader, soc)
    _check_component_lock(reader, projects, soc["rtl"])
    _check_stage_checkouts(reader, tmp_path, soc)
    for stage in ("synth", "pnr"):
        lockfile = projects / f"soc/backend/{stage}/conan.lock"
        assert "demo-cpu-pnr" not in lockfile.read_text()
    _check_route_outputs(reader, cpu)
    _check_route_outputs(reader, soc)
    _exercise_alternative_branch(stub_clis, sandbox, tools_home)
    _check_explicit_results(stub_clis, sandbox, tools_home)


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
from vectra_stub_flow.component_recipes import PhysicalView, PhysicalViews, TechnologyLibraryRecipe


class Recipe(TechnologyLibraryRecipe):
    name = "custom-library"
    version = "1.0"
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
    library = import_module("vectra_stub_flow.packages").TechnologyLibrary(record)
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


def test_typed_package_rejects_another_stage_or_missing_artifact(
    stub_clis: dict[str, Typer],
) -> None:
    assert "be" in stub_clis
    backend = import_module("vectra_stub_flow.be.packages")
    ref = Ref("demo-cpu-pnr/1.0")
    with pytest.raises(InvalidPackage, match="not a result of stage 'pnr'"):
        import_module("vectra_stub_flow").HardMacro.PnR._wrap(Record(ref, {"stage": "synth"}))

    record = Record(
        ref,
        {},
        stage="pnr",
        schema_version="2.0",
        component="demo-cpu",
        primary_ref=Ref("demo-cpu/1.0#aaa"),
    )
    layout = backend.BackendResultPackage(record)
    with pytest.raises(InvalidPackage, match="does not provide gds"):
        _ = layout.gds


@pytest.mark.usefixtures("stub_clis")
def test_scan_tcl_stage_runs_with_typed_netlist_input(tmp_path: Path) -> None:
    backend = import_module("vectra_stub_flow.be.packages")
    dft = import_module("vectra_stub_flow.dft.packages")
    stage = import_module("vectra_stub_flow.dft.stages").ScanTcl
    netlist = tmp_path / "tool" / "chosen-netlist.v"
    netlist.parent.mkdir()
    netlist.write_text("module cpu; endmodule\n")
    rtl = Ref("demo-cpu/1.0#aaa")
    record = Record(
        Ref("demo-cpu-synth/1.0"),
        {"outputs": {"netlist": netlist.name}},
        stage="synth",
        schema_version=backend.NetlistPackage.schema_version,
        component="demo-cpu",
        primary_ref=rtl,
        file_names=(netlist.name,),
    )._with_contents(files={netlist.name: netlist})
    from vectra.api.runtime.stage import Upstream

    catalog = Catalog(configured_home(tmp_path / "conan"))
    context = stage.context(
        catalog,
        rtl,
        upstream=Upstream({"synth": backend.NetlistPackage(record)}),
        recipe=catalog.read_recipe(_EXAMPLE / "projects/cpu/dft/scan-tcl/conanfile.py"),
        stage=stage,
    )
    synth = import_module("vectra_stub_flow").HardMacro.Synthesis
    assert context.upstream[synth].netlist == netlist
    outputs = context.run(tmp_path).outputs
    assert outputs.keys() == {dft.DftOutput.SCAN_TCL}
    assert json.loads(outputs[dft.DftOutput.SCAN_TCL].read_text())["tool_inputs"] == {
        "netlist": netlist.name
    }


@pytest.mark.usefixtures("stub_clis")
def test_stage_accepts_unmounted_external_output_by_absolute_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan_stage = import_module("vectra_stub_flow.dft.stages").ScanTcl
    scan_tcl = import_module("vectra_stub_flow.dft.packages").DftOutput.SCAN_TCL
    package = scan_stage.result
    monkeypatch.setattr(package, "external_outputs", frozenset({scan_tcl}))
    nfs_path = tmp_path / "unmounted" / "scan.tcl"
    package._validate_outputs(scan_stage.name, {scan_tcl: nfs_path})
    with pytest.raises(InvalidPackage, match="requires an absolute path"):
        package._validate_outputs(scan_stage.name, {scan_tcl: Path("scan.tcl")})


@pytest.mark.conan_remote
@pytest.mark.usefixtures("stub_clis")
def test_backend_package_reads_file_roles_and_nfs_links(catalog: Catalog, tmp_path: Path) -> None:
    backend = import_module("vectra_stub_flow.be.packages")
    atpg_data = tmp_path / "tool" / "result.data"
    atpg_data.parent.mkdir()
    atpg_data.write_bytes(b"simulation setup")
    nfs = tmp_path / "nfs" / "result.data"
    roles = {"gds": "gds/result.data", "atpg-simulation-data": "atpg-simulation-data/result.data"}
    files = {roles["gds"]: nfs, roles["atpg-simulation-data"]: atpg_data}
    external = frozenset({roles["gds"]})
    local = PackageInput(
        Ref("demo-cpu-pnr/1.0"),
        {"outputs": roles},
        stage="pnr",
        schema_version="2.0",
        component="demo-cpu",
        files=files,
        external_names=external,
        primary_ref=Ref("demo-cpu/1.0#aaa"),
    )
    package = backend.BackendResultPackage(publish(catalog, FIXTURE_RECIPE, local))

    assert package.has_output(backend.BackendOutput.GDS)
    assert package.gds == nfs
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


def _exercise_alternative_branch(apps: dict[str, Typer], sandbox: Sandbox, home: Path) -> None:
    from vectra._internal.stages import StageLock

    recipe = sandbox.projects / "soc/rtl/conanfile.py"
    config = sandbox.root / "vectra.yaml"
    config.write_text("{}")
    args = ["--conan-home", str(home), "--config", str(config)]
    lock = ["stage-lock", "--recipe", str(recipe)]
    runner = CliRunner()
    rtl = apps["rtl"]
    with trace_operations() as trace:
        result = runner.invoke(rtl, [*args, *lock])
    assert result.exit_code == 0, (result.output, result.exception)
    assert trace.package_downloads == 0
    path = recipe.with_name("components.lock")
    assert not (sandbox.root / "components.lock").exists()
    initial = StageLock.load(path)
    assert initial.components["demo-cpu"].pins().stages["pnr"].startswith("demo-cpu-pnr/1.0#")
    _publish_alternative(apps, sandbox.projects, home)
    _check_workspace_primary(sandbox, home)
    _check_selected_results(rtl, args, recipe)
    result = runner.invoke(rtl, [*args, "stages", "demo-cpu", "--recipe", str(recipe)])
    assert result.exit_code == 0, (result.output, result.exception)
    assert "pnr/1.0 ✓" in result.stdout and "pnr/3.2" in result.stdout
    assert "synth/1.0" in result.stdout and "synth/2.1" in result.stdout
    assert "dft-sim" not in result.stdout and "dft-sim" not in initial.components["demo-cpu"].stages
    assert runner.invoke(rtl, [*args, *lock]).exit_code == 0
    assert StageLock.load(path) == initial
    result = runner.invoke(rtl, [*args, *lock, "--update"])
    assert result.exit_code == 0, (result.output, result.exception)
    assert StageLock.load(path) == initial
    assert runner.invoke(rtl, [*args, *lock, "--refresh", "--component", "demo-cpu"]).exit_code == 0
    assert (
        StageLock.load(path)
        .components["demo-cpu"]
        .pins()
        .stages["pnr"]
        .startswith("demo-cpu-pnr/3.2#")
    )
    # The previously published SoC uses the history frozen by synthesis.
    route_lint = _call(apps["be"], home, "lint", sandbox.projects / "soc/backend/pnr/conanfile.py")
    _check_macro_views(route_lint, ("lib", "lef", "gds"))
    assert "demo-cpu-pnr/1.0#" in str(route_lint["macros"])
    recipe.write_text(recipe.read_text().replace('HardMacro.PnR: "latest"', 'HardMacro.PnR: "1.0"'))
    assert runner.invoke(rtl, [*args, *lock]).exit_code == 1
    assert runner.invoke(rtl, [*args, *lock, "--refresh"]).exit_code == 0
    assert StageLock.load(path) == initial
    _check_pending_route(rtl, recipe, home)


def _check_workspace_primary(sandbox: Sandbox, home: Path) -> None:
    from vectra._internal.stages import StageLock

    catalog = Catalog(home)
    workspace = Workspace(catalog, sandbox.root / "stage-workspace/conanws.yml")
    rtl = copytree(
        sandbox.projects / "soc/rtl",
        sandbox.root / "checkout/soc/rtl",
        ignore=ignore_patterns(".git"),
    )
    workspace.add(rtl)
    recipe = catalog.read_recipe(sandbox.projects / "soc/dft/dft-rtl/conanfile.py")
    path = rtl / "components.lock"
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.chdir(workspace.path.parent)
        context = catalog.context(recipe)
        with trace_operations() as trace:
            assert context._stage_plan.path is None
            assert context._stage_plan.snapshot == StageLock.load(path)
        assert not trace.commands
        result = context.components["demo-cpu"].result()
        assert result.ref.without_revision() == Ref("demo-cpu-pnr/1.0")

        _check_pending_workspace_stage(catalog, sandbox.projects, path)
        with pytest.raises(InvalidPackage, match="stage-lock --update"):
            catalog.context(recipe).components["demo-cpu"].result()

        path.write_text("{}")
        with pytest.raises(InvalidPackage, match=r"components\.lock"):
            catalog.context(recipe).components["demo-cpu"].result()

        path.unlink()
        result = catalog.context(recipe).components["demo-cpu"].result()
        assert result.ref.without_revision() == Ref("demo-cpu-pnr/3.2")


def _check_pending_workspace_stage(catalog: Catalog, projects: Path, path: Path) -> None:
    data = yaml.safe_load(path.read_text())
    data["components"]["demo-cpu"]["stages"] = {"pnr": None}
    path.write_text(yaml.safe_dump(data))
    # Published SoC synthesis already used CPU Route 1.0.
    recipe = catalog.read_recipe(projects / "soc/backend/pnr/conanfile.py")
    context = catalog.context(recipe)
    with pytest.raises(Conflict, match=r"outside components\.lock for demo-cpu"):
        context._stage_plan.resolve_component(catalog, "demo-cpu")


def _check_selected_results(app: Typer, args: list[str], recipe: Path) -> None:
    command = [*args, "stages", "demo-cpu", "--selected", "--recipe", str(recipe)]
    with trace_operations() as trace:
        result = CliRunner().invoke(app, command)
    assert result.exit_code == 0, (result.output, result.exception)
    assert trace.package_downloads == 0
    assert "components.lock" in result.stdout and "pnr/3.2" not in result.stdout
    assert "pnr/1.0 (requested latest)" in result.stdout
    assert "synth/1.0 (predecessor)" in result.stdout
    verbose = CliRunner().invoke(app, [*command, "--verbose"])
    assert "package_id:" in verbose.stdout and "demo-cpu-pnr/1.0#" in verbose.stdout


def _check_pending_route(app: Typer, recipe: Path, home: Path) -> None:
    from vectra._internal.stages import StageLock

    recipe.write_text(recipe.read_text().replace('HardMacro.PnR: "1.0"', 'HardMacro.PnR: "9.0"'))
    path = recipe.with_name("components.lock")
    args = ["--conan-home", str(home)]
    option = ["--recipe", str(recipe)]
    runner = CliRunner()
    result = runner.invoke(app, [*args, "stage-lock", "--refresh", *option])
    assert result.exit_code == 0, (result.output, result.exception)
    snapshot = StageLock.load(path)
    assert snapshot.components["demo-cpu"].stages == {"pnr": None}
    tree = runner.invoke(app, [*args, "stages", "demo-cpu", *option])
    assert tree.exit_code == 0 and "pnr (unavailable in snapshot)" in tree.stdout
    selected = runner.invoke(app, [*args, "stages", "demo-cpu", "--selected", *option])
    assert "pnr (requested 9.0, pending in components.lock)" in selected.stdout
    # Alternative routes remain visible even when the requested version is missing.
    assert "pnr/3.2" in tree.stdout and "pnr/3.2 ✓" not in tree.stdout
    lint = [*args, "lint", "soc", *option]
    assert runner.invoke(app, lint).exit_code == 0
    blocked = runner.invoke(app, [*lint, "--physical"])
    assert blocked.exit_code == 1 and "stage-lock --update" in blocked.stderr
    _check_partial_publication(app, recipe, home)


def _check_partial_publication(app: Typer, recipe: Path, home: Path) -> None:
    path = recipe.with_name("components.lock")
    git_commit(
        recipe.parent, {path.name: path.read_bytes(), recipe.name: recipe.read_bytes()}, push=True
    )
    published = _call(app, home, "publish", recipe)
    assert published["component_results"] == {"demo-cpu": {"pnr": "9.0"}}
    assert published["stage_lock"] == yaml.safe_load(path.read_text())
    before = path.read_bytes()
    refresh = CliRunner().invoke(
        app,
        [
            "--conan-home",
            str(home),
            "stage-lock",
            "--recipe",
            str(recipe),
            "--refresh",
            "--component",
            "demo-cpu",
        ],
    )
    assert refresh.exit_code == 1 and "No compatible pnr" in refresh.stderr
    assert path.read_bytes() == before


@pytest.mark.conan_remote
@pytest.mark.parametrize(
    "repositories",
    [
        pytest.param(("stdlib/rtl", "cpu/rtl", "cpu/backend", "cpu/dft"), id="grouped-by-team"),
        pytest.param(
            (
                "stdlib/rtl",
                "cpu/rtl",
                "cpu/dft/dft-rtl",
                "cpu/backend/synth-rtl",
                "cpu/backend/pnr-rtl",
            ),
            id="one-per-stage",
        ),
        pytest.param((".",), id="shared-repository"),
    ],
)
def test_direct_synthesis_chooses_rtl_without_pinning_dft(
    stub_clis: dict[str, Typer],
    conan_server: LocalServer,
    tmp_path: Path,
    repositories: tuple[str, ...],
) -> None:
    env = Sandbox(conan_server, tmp_path / "direct")
    projects = env.load_projects(_EXAMPLE / "projects", repositories=repositories)
    home = conan_server.configure(tmp_path / "tools")
    catalog = Catalog(home)
    for project in ("stdlib", "cpu"):
        path = projects / project / "rtl/conanfile.py"
        catalog.context(locked_recipe(catalog, path, commit=True), expected=StageContext).publish()
    cpu = projects / "cpu"
    dft = cpu / "dft/dft-rtl/conanfile.py"
    _commit_stage_lock(stub_clis["dft"], home, dft)
    _call(stub_clis["dft"], home, "dft-rtl", dft, "--publish")

    board = write_rtl_recipe(
        tmp_path / "board",
        Ref("board/1.0"),
        '    requires_packages = ("demo-cpu/1.0",)\n',
    )
    owner = locked_recipe(catalog, board)
    assert isinstance(owner, RtlRecipe)
    _check_default_final(stub_clis["rtl"], home, board)
    plan = catalog.context(owner)._stage_plan
    plan.freeze(catalog).save(owner.stage_lockfile)
    assert plan.locked()["demo-cpu"].stages == {"pnr": None}

    _publish_direct_route(stub_clis, home, cpu)
    plan.freeze(catalog, update=True).save(owner.stage_lockfile)
    _check_direct_history(env.new_catalog().context(owner, expected=RtlContext))
    _check_rtl_dependency_cache(env.new_catalog().context(owner, expected=RtlContext), cpu / "rtl")
    _check_independent_results(env.new_catalog(), tmp_path)
    _check_route_workspace(env.workspace(), cpu / "backend/pnr-rtl")


def _check_default_final(app: Typer, home: Path, board: Path) -> None:
    args = ["--conan-home", str(home), "stages", "demo-cpu", "--recipe", str(board), "--selected"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, (result.output, result.exception)
    assert "live selection" in result.stdout
    assert "pnr (default final, latest, unavailable)" in result.stdout
    assert not board.with_name("components.lock").exists()


def _check_route_workspace(workspace: Workspace, original: Path) -> None:
    ref = Ref("demo-cpu-pnr/4.0")
    opened = workspace.open(ref)
    assert workspace.members == {ref: opened}
    assert opened.relative_to(git_root(opened)) == original.relative_to(git_root(original))
    for name in ("conanfile.py", "conan.lock"):
        assert (opened / name).read_bytes() == (original / name).read_bytes()


def _publish_direct_route(stub_clis: dict[str, Typer], home: Path, cpu: Path) -> None:
    for team, command, folder in (
        ("be", "synth", "backend/synth-rtl"),
        ("be", "pnr", "backend/pnr-rtl"),
    ):
        recipe = cpu / folder / "conanfile.py"
        _commit_stage_lock(stub_clis[team], home, recipe)
        _call(stub_clis[team], home, command, recipe, "--publish")


def _check_direct_history(context: RtlContext) -> None:
    backend = import_module("vectra_stub_flow.be.packages")
    with trace_operations() as trace:
        macro = import_module("vectra_stub_flow").HardMacro
        cpu = context.components["demo-cpu"]
        assert cpu.selected_stages == {"rtl", "synth", "pnr"}
        assert trace.package_downloads == 0
        assert "demo-cpu" not in context._selected_stages
        netlist = cpu.result(macro.Synthesis)
        assert set(context._selected_stages["demo-cpu"].stages) == {"synth"}
        count = len(trace.commands)
        assert cpu.result(macro.Synthesis) is netlist
        assert cpu.selected_stages == {"rtl", "synth", "pnr"}
        assert len(trace.commands) == count
    assert trace.package_downloads == 1
    layout = cpu.result(macro.PnR)
    assert type(layout) is backend.BackendResultPackage
    assert layout.atpg_simulation_data is None
    assert "scan_tcl" not in json.loads(layout.gds.read_text())["tool_inputs"]
    assert layout is cpu.result()
    assert set(context._selected_stages["demo-cpu"].stages) == {"synth", "pnr"}
    assert set(json.loads(netlist.netlist.read_text())["tool_inputs"]["rtl"]) == {
        "cpu.sv",
        "util.sv",
    }
    with pytest.raises(
        InvalidPackage, match=r"Missing stage dft-rtl.*Selected stages: pnr, rtl, synth"
    ):
        context.components["demo-cpu"].result(macro.DftInsertion)


@pytest.mark.usefixtures("stub_clis")
@pytest.mark.parametrize(
    ("stage", "keys", "message"),
    [
        ("Synthesis", ("rtl", "dft-rtl"), "exactly one input"),
        ("Synthesis", ("scan-tcl",), "exactly one input"),
        ("PnR", ("scan-tcl",), "requires synth"),
        ("DftSimulation", ("pnr",), "ATPG simulation data"),
    ],
)
def test_stage_rejects_unsuitable_inputs(
    stage: str, keys: tuple[str, ...], message: str, tmp_path: Path
) -> None:
    from vectra.api.runtime.stage import Upstream

    macro = import_module("vectra_stub_flow").HardMacro
    definition = getattr(macro, stage)
    primary = Ref("demo-cpu/1.0#aaa")
    producers = {s.name: s for s in (macro.RTL, macro.DftInsertion, macro.ScanTcl, macro.PnR)}
    inputs = {}
    for key in keys:
        result = producers[key].result
        if key == "rtl":
            record = Record(
                primary,
                {"rtl_kind": "hard-macro"},
                primary=True,
                has_source=True,
                schema_version=result.schema_version,
            )
        else:
            record = Record(
                Ref(f"demo-cpu-{key}/1.0"),
                stage=key,
                primary_ref=primary,
                component="demo-cpu",
                schema_version=result.schema_version,
            )
        inputs[key] = result(record)
    catalog = Catalog(configured_home(tmp_path / "conan"))
    context = definition.context(
        catalog,
        primary,
        stage=definition,
        recipe=catalog.read_recipe(_EXAMPLE / "projects/cpu/rtl/conanfile.py"),
        upstream=Upstream(inputs),
    )
    with pytest.raises(InvalidPackage, match=message):
        context.validate_inputs()


def _check_rtl_dependency_cache(context: RtlContext, rtl: Path) -> None:
    relative = rtl.relative_to(git_root(rtl))
    with trace_operations() as trace:
        rtl_stage = import_module("vectra_stub_flow").HardMacro.RTL
        cpu = context.components["demo-cpu"].result(rtl_stage)
        assert cpu.source and (cpu.source / relative / "cpu.sv").is_file()
        assert context.components["demo-cpu"].result(rtl_stage) is cpu
        assert not context._selected_stages
    assert trace.installs == 1
    assert sum(cmd[:2] == ("graph", "info") for cmd in trace.commands) == 1


def _check_independent_results(catalog: Catalog, tmp_path: Path) -> None:
    macro = import_module("vectra_stub_flow").HardMacro
    board = write_rtl_recipe(
        tmp_path / "independent",
        Ref("independent/1.0"),
        """    from vectra_stub_flow import HardMacro
    requires_packages = ("demo-cpu/1.0",)
    component_results = {"demo-cpu": {HardMacro.PnR: "4.0", HardMacro.DftInsertion: "1.0"}}
""",
    )
    owner = locked_recipe(catalog, board)
    assert isinstance(owner, RtlRecipe)
    owner.lock_components(catalog)
    context = catalog.context(owner, expected=RtlContext)
    cpu = context.components["demo-cpu"]
    assert cpu.selected_stages == {"rtl", "pnr", "synth", "dft-rtl"}
    cpu.result()
    assert set(context._selected_stages["demo-cpu"].stages) == {"pnr", "synth"}
    cpu.result(macro.DftInsertion)
    assert set(context._selected_stages["demo-cpu"].stages) == {"pnr", "synth", "dft-rtl"}


@pytest.mark.conan_remote
@pytest.mark.usefixtures("stub_clis")
def test_generated_primary_only_runs_explicitly(catalog: Catalog, tmp_path: Path) -> None:
    from vectra_rtl import source_list

    from vectra.api.runtime import StageResult

    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra_stub_flow import HardMacro
from vectra_stub_flow.rtl.generated import GeneratedRTL

class Generated(HardMacro.RtlRecipe):
    name = "generated-macro"
    version = "1.0"
    from vectra.api.recipes import Component
    component_type = Component(primary=GeneratedRTL, final=HardMacro.PnR)
    track_sources = False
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
    ctx = catalog.context(recipe, expected=StageContext)
    with pytest.raises(InvalidPackage, match="prepared result"):
        ctx.publish()
    with pytest.raises(InvalidPackage, match=r"register\.sv"):
        ctx.publish(StageResult({}))
    result = ctx.run()
    assert isinstance(result, StageResult)
    width.write_text("invalid if run twice")
    release = ctx.publish(result)
    assert set(release.file_names) == {"rtl/sources.yaml", "rtl/register.sv"}
    (generated,) = source_list(catalog, release.ref, target="synth").files
    assert "logic [7:0] d" in generated.read_text()


def _check_explicit_results(apps: dict[str, Typer], sandbox: Sandbox, home: Path) -> None:
    """Resolve each requested stage independently for the same primary."""
    from dataclasses import replace

    _publish_direct_route(apps, home, sandbox.projects / "cpu")
    path = write_rtl_recipe(
        sandbox.root / "multi-result",
        Ref("consumer/1.0"),
        '    requires_packages = ("demo-cpu/1.0",)\n'
        "    from vectra_stub_flow import HardMacro\n"
        '    component_results = {"demo-cpu": {HardMacro.PnR: "3.2"}}\n',
    )
    catalog = sandbox.new_catalog()
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, RtlRecipe)
    plan = catalog.context(recipe)._stage_plan
    initial = plan.freeze(catalog)
    cpu = initial.components["demo-cpu"]
    # A single request for layout pins its actual inputs, even with Synth 4.0 available.
    assert {name: binary.partition("#")[0] for name, binary in cpu.pins().stages.items()} == {
        "pnr": "demo-cpu-pnr/3.2",
        "scan-tcl": "demo-cpu-scan-tcl/1.2",
        "synth": "demo-cpu-synth/2.1",
        "dft-rtl": "demo-cpu-dft-rtl/1.1",
    }
    initial.save(recipe.stage_lockfile)
    backend = import_module("vectra_stub_flow.be.packages")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backend.BackendResultPackage, "schema_version", "3.0")
        with pytest.raises(InvalidPackage, match=r"BackendResultPackage supports 3\.x"):
            catalog.context(recipe).components["demo-cpu"].result()
    direct = replace(
        plan,
        components={
            "demo-cpu": replace(
                plan.components["demo-cpu"],
                packages={"pnr": "demo-cpu-pnr"},
                results={"pnr": "latest"},
            )
        },
    )
    assert direct.resolve_component(catalog, "demo-cpu") == cpu.pins()
    refreshed = direct.freeze(catalog, refresh=True, component="demo-cpu")
    assert set(refreshed.components["demo-cpu"].stages) == {"synth", "pnr"}
    assert refreshed.components["demo-cpu"].primary == cpu.primary
    assert refreshed.components["demo-cpu"].package_id == cpu.package_id


def _soc_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    home = configured_home(tmp_path / "conan")
    catalog = Catalog(home)
    projects = copytree(_EXAMPLE / "projects", tmp_path / "projects")
    root = projects / "soc/rtl"
    monkeypatch.chdir(root)
    workspace = Workspace(catalog)
    for name in ("stdlib/rtl", "cpu/rtl", "irq-router/rtl", "techlib", *_SRAM_NAMES):
        workspace.add(projects / name)
    locked_recipe(catalog, root / "conanfile.py")
    return root, home


def test_edalize_soc_workspace(
    stub_clis: dict[str, Typer], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, home = _soc_workspace(tmp_path, monkeypatch)
    runner = CliRunner()
    app = stub_clis["rtl"]
    args = ["--conan-home", str(home)]
    with trace_operations() as trace:
        result = runner.invoke(app, [*args, "icarus", "--generate-only"])
    assert result.exit_code == 0, (result.output, result.exception)
    assert sum(cmd[:2] == ("graph", "info") for cmd in trace.commands) == 1
    for top in ("soc_tb", "soc_trace_tb"):
        directory = root / ".build/icarus" / top
        assert (directory / "Makefile").is_file()
        assert "stdcells.sv" in (directory / f"vectra_{top}.scr").read_text()
        assert not (directory / f"vectra_{top}").exists()
    result = runner.invoke(
        app, [*args, "icarus", "soc_trace_tb", "-t", "sim-trace", "--generate-only"]
    )
    assert result.exit_code == 0, (result.output, result.exception)
    assert (
        "IRQ_ROUTER_TRACE"
        in (root / ".build/icarus/soc_trace_tb/vectra_soc_trace_tb.scr").read_text()
    )


@pytest.mark.skipif(
    not all(map(which, ("make", "iverilog", "vvp", "verilator"))),
    reason="requires Icarus and Verilator",
)
def test_edalize_executes_soc_tools(
    stub_clis: dict[str, Typer], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, home = _soc_workspace(tmp_path, monkeypatch)
    runner = CliRunner()
    app = stub_clis["rtl"]
    args = ["--conan-home", str(home)]
    result = runner.invoke(app, [*args, "icarus"])
    assert result.exit_code == 0, (result.output, result.exception)
    for top in ("soc_tb", "soc_trace_tb"):
        assert (root / ".build/icarus" / top / f"vectra_{top}").is_file()
    result = runner.invoke(app, [*args, "verilator", "soc", "-t", "lint"])
    assert result.exit_code == 0, (result.output, result.exception)
    assert "--lint-only" in (root / ".build/verilator/soc/vectra_soc.vc").read_text()


@pytest.mark.skipif(not all(map(which, ("make", "iverilog", "vvp"))), reason="requires Icarus")
@pytest.mark.parametrize("body", ["bad syntax", 'initial $fatal(1, "failed");'])
def test_icarus_reports_failures(
    stub_clis: dict[str, Typer], tmp_path: Path, body: str, capfd: pytest.CaptureFixture[str]
) -> None:
    home = configured_home(tmp_path / "conan")
    recipe = write_rtl_recipe(tmp_path, Ref("demo.test/1.0"))
    (tmp_path / "tb.sv").write_text(f"module tb; {body} endmodule\n")
    (tmp_path / "sources.yaml").write_text(
        "filesets: {rtl: {add: [tb.sv]}}\ntargets: {sim: {filesets: [rtl], tops: [tb]}}\n"
    )
    locked_recipe(Catalog(home), recipe)
    result = CliRunner().invoke(
        stub_clis["rtl"], ["--conan-home", str(home), "icarus", "--recipe", str(recipe)]
    )
    assert result.exit_code == 1, (result.output, result.exception)
    assert "icarus failed for tb" in result.stderr
    output = capfd.readouterr()
    assert "tb.sv" in output.out + output.err
