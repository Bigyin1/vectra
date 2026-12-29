"""Interrupt the real CLI and Make without requiring a commercial simulator."""

import os
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

import pytest
from rich.text import Text
from typer.testing import CliRunner

from tests.helpers import locked_recipe, write_rtl_recipe
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
from vectra.testing.configuration import configured_home
from vectra.tools.main import app

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")

_XRUN = """\
import os, signal, subprocess, sys, time
from pathlib import Path

worker = sys.argv[1] == "worker"
role = "worker" if worker else "tool"
stopping = False

def stop(number, frame):
    global stopping
    Path(f"{role}.{number}").touch()
    if not worker or os.environ["BEHAVIOR"] == "graceful":
        stopping = True

if "-elaborate" in sys.argv and os.environ["PHASE"] == "sim":
    sys.exit(0)
signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
if worker:
    Path("group").write_text(str(os.getpgrp()))
    Path("ready").touch()
else:
    child = subprocess.Popen([sys.executable, __file__, "worker"])
while not stopping:
    time.sleep(0.01)
if worker:
    time.sleep(0.1)
    Path("flushed").touch()
elif os.environ["BEHAVIOR"] == "graceful":
    child.wait()
"""


def _project(root: Path) -> Path:
    home = configured_home(root / "conan")
    locked_recipe(Catalog(home), write_rtl_recipe(root, Ref("demo.interrupt/1.0")))
    (root / "bench.sv").touch()
    (root / "sources.yaml").write_text(
        "filesets: {tb: [bench.sv]}\ntargets: {sim: {filesets: [tb], tops: [first, second]}}\n"
    )
    tool = root / "xrun"
    tool.write_text(f"#!{sys.executable}\n" + _XRUN)
    tool.chmod(0o700)
    return home


def _wait_for(path: Path, cli: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + 10
    while not path.exists():
        if cli.poll() is not None:
            pytest.fail(str(cli.communicate(timeout=2)))
        assert time.monotonic() < deadline, path
        time.sleep(0.02)


@pytest.mark.parametrize(
    ("phase", "signum", "behavior"),
    [
        ("pre_build", signal.SIGINT, "graceful"),
        ("elab", signal.SIGINT, "graceful"),
        ("sim", signal.SIGTERM, "graceful"),
        ("sim", signal.SIGINT, "repeat"),
        ("sim", signal.SIGINT, "timeout"),
    ],
)
def test_interrupt_simulation_group(tmp_path: Path, phase: str, signum: int, behavior: str) -> None:
    home = _project(tmp_path)
    if phase == "pre_build":
        (tmp_path / "sources.yaml").write_text(
            "scripts: {prepare: {cmd: [xrun, hook]}}\n"
            "filesets: {tb: [bench.sv]}\n"
            "targets: {sim: {filesets: [tb], tops: [first], hooks: {pre_build: [prepare]}}}\n"
        )
    folder = tmp_path / ".vectra/xcelium/sim/first"
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", PHASE=phase, BEHAVIOR=behavior)
    script = "from vectra._internal.rtl.tools import runner; from vectra.tools.main import app; "
    if behavior == "timeout":
        script += "runner._GRACE = runner._TERMINATE = 0.3; "
    command = [sys.executable, "-c", script + "app()", "--conan-home", str(home), "xcelium", "sim"]
    with subprocess.Popen(  # noqa: S603 - real CLI with a local test executable.
        command,
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as cli:
        try:
            _wait_for(folder / "ready", cli)
            os.killpg(cli.pid, signum)
            if behavior == "repeat":
                _wait_for(folder / f"worker.{int(signum)}", cli)
                cli.send_signal(signal.SIGINT)
            # Even an orphaned worker inherits the pipes, keeping communicate open.
            _, stderr = cli.communicate(timeout=5)
        except BaseException:
            _cleanup(cli, folder)
            raise
    assert (folder / ".vectra-elab").exists() == (phase == "sim")
    _check_shutdown(folder, signum, behavior, stderr)
    assert cli.returncode == 128 + signum, stderr


def _cleanup(cli: subprocess.Popen[str], folder: Path) -> None:
    cli.kill()
    with suppress(FileNotFoundError, ProcessLookupError):
        group = int((folder / "group").read_text())
        if group > 1 and group != os.getpgrp():
            os.killpg(group, signal.SIGKILL)


def _check_shutdown(folder: Path, signum: int, behavior: str, stderr: str) -> None:
    assert "Interrupted." in stderr and "Traceback" not in stderr
    assert (folder / f"tool.{int(signum)}").exists()
    assert (folder / f"worker.{int(signum)}").exists()
    assert (folder / "flushed").exists() == (behavior == "graceful")
    assert (folder / f"worker.{int(signal.SIGTERM)}").exists() == (
        behavior == "timeout" or signum == signal.SIGTERM
    )
    assert ("Forced simulation shutdown" in stderr) == (behavior != "graceful")
    assert not (folder.parent / "second").exists()


@pytest.mark.parametrize(
    "args",
    [
        ["sim", "--run-only", "--flag", "trace"],
        ["sim", "--run-only", "--xrun_options=-quiet"],
        ["elab", "--run-only"],
        ["sim", "--setup-only", "--run-only"],
        ["gui", "--run-only"],
    ],
)
def test_invalid_reuse(tmp_path: Path, args: list[str]) -> None:
    home = _project(tmp_path)
    result = CliRunner().invoke(
        app,
        ["--conan-home", str(home), "xcelium", *args, "--recipe", str(tmp_path / "conanfile.py")],
    )
    assert result.exit_code != 0
    assert "--run-only" in Text.from_ansi(result.stderr).plain
    assert not (tmp_path / ".vectra/xcelium/sim/first/Makefile").exists()


@pytest.mark.parametrize("target,top", [("../other", "tb"), ("sim", "../other")])
def test_replay_rejects_paths(tmp_path: Path, target: str, top: str) -> None:
    result = CliRunner().invoke(
        app,
        ["vcs", "sim", "--run-only", "-t", target, top, "--recipe", str(tmp_path / "conanfile.py")],
    )
    assert result.exit_code != 0
    assert "Invalid RTL target" in result.stderr or "Expected a simple module name" in result.stderr
    assert not (tmp_path / ".vectra").exists()
