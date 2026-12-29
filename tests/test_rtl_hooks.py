"""Exercise global flags and simulation hooks through the CLI and Make."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from rich.text import Text
from typer.testing import CliRunner

from tests.helpers import locked_recipe, write_rtl_recipe
from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
from vectra._internal.rtl.sources.manifest import SourcesManifest
from vectra.testing.configuration import configured_home
from vectra.tools.main import app


def _invoke(root: Path, *args: str, ok: bool = True) -> str:
    result = CliRunner().invoke(
        app, ["--conan-home", str(root / "conan"), *args, "--recipe", str(root / "conanfile.py")]
    )
    assert (result.exit_code == 0) == ok, (result.output, result.exception)
    return result.stdout if ok else Text.from_ansi(result.stderr).plain


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    locked_recipe(
        Catalog(configured_home(tmp_path / "conan")),
        write_rtl_recipe(tmp_path, Ref("demo.hooks/1.0")),
    )
    (tmp_path / "bench.sv").write_text("module bench; endmodule\n")
    (tmp_path / "record.sh").write_text('printf "%s|%s\\n" "$1" "$LABEL" >> events\n')
    tool = tmp_path / "xrun"
    tool.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> events\n')
    tool.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    (tmp_path / "sources.yaml").write_text("""\
filesets:
  rtl: [bench.sv]
scripts:
  prepare:
    cmd: [sh, "${ROOT}/record.sh", 'one $(echo bad)']
    env: {LABEL: "data $two"}
  check:
    cmd: [sh, "${ROOT}/record.sh", done]
    env: {LABEL: check}
targets:
  sim:
    filesets: [rtl]
    tops: [bench]
    flags: {trace: false, size: 2}
    select:
      flags.trace:
        "true": {defines: [TRACE]}
        "false": {}
      flags.size:
        "2": {defines: [SIZE=2]}
        "4": {defines: [SIZE=4]}
      flags.tool:
        xcelium: {defines: [XRUN]}
        default: {}
    hooks:
      pre_build: [prepare, check]
      post_build: [check]
      pre_run: [prepare]
      post_run: [check]
""")
    return tmp_path


def test_cli_flags_and_setup_without_execution(project: Path) -> None:
    assert "+define+SIZE=2" in _invoke(project, "rtl", "sources")
    flags = ("--flag", "trace", "--flag", "size=4")
    listing = _invoke(project, "rtl", "sources", *flags)
    assert "+define+TRACE" in listing and "+define+SIZE=4" in listing
    assert "XRUN" not in listing
    assert "passed" in _invoke(project, "slang", *flags)
    _invoke(project, "xcelium", "sim", "--setup-only", *flags)
    folder = project / ".vectra/xcelium/sim/bench"
    edam = json.loads((folder / "edam.json").read_text())
    assert "+define+XRUN" in edam["flow_options"]["xrun_options"]
    assert "+define+TRACE" in edam["flow_options"]["xrun_options"]
    assert edam["hooks"]["pre_run"][0]["env"] == {"LABEL": "data $two"}
    assert not (folder / "events").exists()
    assert "--flag" in _invoke(project, "rtl", "sources", "--flag", "trace=", ok=False)


@pytest.mark.parametrize("name", ["target", "tool", "eda_vendor"])
def test_builtin_flags_are_reserved(project: Path, name: str) -> None:
    error = _invoke(project, "rtl", "sources", "--flag", f"{name}=custom", ok=False)
    assert "Reserved RTL flag" in error and name in error
    (project / "sources.yaml").write_text(f"targets: {{sim: {{flags: {{{name}: custom}}}}}}\n")
    with pytest.raises(InvalidPackage, match=f"Reserved RTL flags in sim: {name}"):
        SourcesManifest.load(project)


@pytest.mark.parametrize(
    ("tool", "key", "value"),
    [
        ("vcs", "vcs_options", "-debug_access+pp"),
        ("verilator", "verilator_options", "--assert"),
        ("xcelium", "xrun_options", "-quiet"),
    ],
)
def test_tool_cli_options_are_specific_to_the_selected_adapter(
    project: Path, tool: str, key: str, value: str
) -> None:
    folder = Path(_invoke(project, tool, "sim", "--setup-only", f"--{key}={value}").strip())
    options = json.loads((folder / "edam.json").read_text())["flow_options"]
    assert options[key][-1] == value
    wrong = "--vcs_options" if tool != "vcs" else "--xrun_options"
    assert wrong in _invoke(project, tool, "sim", "--setup-only", f"{wrong}=x", ok=False)


@pytest.mark.parametrize("value", ["", '"mismatch', "'a\nb'"])
def test_invalid_tool_options_are_rejected(project: Path, value: str) -> None:
    output = _invoke(project, "xcelium", "sim", f"--run_options={value}", ok=False)
    assert "Invalid value" in output
    assert not (project / ".vectra/xcelium").exists()


@pytest.mark.parametrize(
    ("tool", "key", "options"),
    [
        ("xcelium", "xrun_options", "-quiet"),
        ("vcs", "vcs_options", "-full64"),
        ("verilator", "verilator_options", "--assert"),
    ],
)
def test_presets_generate_the_same_project_as_run(
    project: Path, tool: str, key: str, options: str
) -> None:
    common = ("--setup-only", f"--{key}={options}", "--run_options=+trace", "--flag=trace")
    for mode, extra in (("sim", ()), ("elab", ("--build-only",)), ("gui", ("--run_options=-gui",))):
        if tool == "verilator" and mode != "sim":
            continue
        folder = Path(_invoke(project, tool, mode, *common).strip())
        outputs = {path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()}
        assert {"edam.json", "Makefile"} <= outputs.keys()
        for name in outputs:
            (folder / name).unlink()
        direct = _invoke(project, "run", "--tool", tool, *extra, *common)
        assert Path(direct.strip()) == folder
        assert {
            path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()
        } == outputs


def test_gui_option_is_added_once(project: Path) -> None:
    with (project / "sources.yaml").open("a") as manifest:
        manifest.write("    tools: {vcs: {run_options: [-gui]}}\n")
    folder = Path(_invoke(project, "run", "--tool=vcs", "--setup-only").strip())
    assert "-debug_access+all" in (folder / "vcs.f").read_text()
    gui_lines = [line for line in (folder / "Makefile").read_text().splitlines() if "-gui" in line]
    assert gui_lines and all(line.count("-gui") == 1 for line in gui_lines)


def test_run_rejects_mismatched_options(project: Path) -> None:
    error = _invoke(project, "run", "--tool=xcelium", "--vcs_options=-quiet", ok=False)
    assert "--xrun_options" in error
    assert "--build-only" in _invoke(
        project, "run", "--tool=xcelium", "--build-only", "--run_options=-gui", ok=False
    )
    assert "does not support gui" in _invoke(
        project, "run", "--tool=verilator", "--run_options=-gui", ok=False
    )


def test_setup_and_replay_keep_literal_run_options(project: Path) -> None:
    (project / "xrun").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > arguments\n')
    folder = Path(_invoke(project, "xcelium", "elab").strip())
    _invoke(project, "xcelium", "sim", "--setup-only", "--run_options=+base")
    saved = (folder / "Makefile").read_bytes()
    literal = "+value=one $two #three $(echo bad) ; four"
    _invoke(
        project,
        "run",
        "--tool=xcelium",
        "--run-only",
        "--run_options=+a +b",
        f"--run_options='{literal}'",
    )
    assert (folder / "arguments").read_text().splitlines() == ["-R", "+base", "+a", "+b", literal]
    _invoke(project, "xcelium", "sim", "--run-only")
    assert (folder / "arguments").read_text().splitlines() == ["-R", "+base"]
    assert (folder / "Makefile").read_bytes() == saved
    _invoke(project, "xcelium", "sim", "--setup-only", "--xrun_options=-quiet")
    assert not (folder / ".vectra-elab").exists()


def test_setup_with_different_flags_invalidates_old_build(project: Path) -> None:
    folder = Path(_invoke(project, "xcelium", "elab").strip())
    _invoke(project, "xcelium", "sim", "--setup-only")
    assert (folder / ".vectra-elab").exists()
    _invoke(project, "xcelium", "sim", "--setup-only", "--flag", "trace")
    assert "No successful build" in _invoke(project, "xcelium", "sim", "--run-only", ok=False)


def test_build_and_replay_hooks_are_make_recipes(project: Path) -> None:
    folder = Path(_invoke(project, "xcelium", "elab").strip())
    events = folder / "events"
    prepare = "one $(echo bad)|data $two"
    build = [prepare, "done|check", "-elaborate", "done|check"]
    run = [prepare, "-R", "done|check"]
    assert events.read_text().splitlines() == build
    _invoke(project, "xcelium", "gui", "--run-only")
    assert events.read_text().splitlines() == build + run
    make = shutil.which("make")
    assert make
    subprocess.run([make, "-B", "sim"], cwd=folder, check=True)  # noqa: S603 - Local generated project.
    assert events.read_text().splitlines() == (build + run) * 2


@pytest.mark.parametrize("phase", ["pre_build", "post_build", "pre_run", "post_run"])
def test_failed_hook_stops_make(project: Path, phase: str) -> None:
    (project / "sources.yaml").write_text(f"""\
filesets: {{rtl: [bench.sv]}}
scripts:
  stop: {{cmd: [sh, "-c", "exit 9"]}}
  later: {{cmd: [touch, unexpected]}}
targets:
  sim:
    filesets: [rtl]
    tops: [bench]
    hooks: {{{phase}: [stop, later]}}
""")
    folder = project / ".vectra/xcelium/sim/bench"
    folder.mkdir(parents=True)
    stamp = folder / ".vectra-elab"
    _invoke(project, "xcelium", "sim", "--setup-only")
    stamp.touch()
    assert "failed" in _invoke(project, "xcelium", "sim", ok=False)
    assert not (folder / "unexpected").exists()
    assert stamp.is_file() == phase.endswith("_run")
    events = folder / "events"
    assert events.exists() == (phase != "pre_build")
    if events.exists():
        assert ("-R" in events.read_text()) == (phase == "post_run")


@pytest.mark.parametrize(
    "target",
    [
        "hooks: {pre_run: [missing]}",
        "hooks: {other: []}",
        "dependency_targets: {}",
        "flags: {bad.name: abc}",
    ],
)
def test_invalid_target_settings(tmp_path: Path, target: str) -> None:
    (tmp_path / "sources.yaml").write_text(f"targets: {{sim: {{{target}}}}}\n")
    with pytest.raises(InvalidPackage, match="Invalid source manifest"):
        SourcesManifest.load(tmp_path)
