"""Run a foreground EDA command and interrupt its entire POSIX process group."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from types import FrameType

_GRACE = 10.0
_TERMINATE = 2.0
_POLL = 0.05


class ToolInterrupted(KeyboardInterrupt):
    """Report the original signal even when a tool needs escalation."""

    def __init__(self, signum: int) -> None:
        super().__init__()
        self.signum = signum


@contextmanager
def _interrupts() -> Iterator[list[int]]:
    pending: list[int] = []

    def request(signum: int, _frame: FrameType | None) -> None:
        pending.append(signum)

    signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    previous = {sig: signal.signal(sig, request) for sig in signals}
    try:
        yield pending
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _send(group: int, signum: int) -> bool:
    try:
        os.killpg(group, signum)
    except ProcessLookupError:
        return False
    return True


def _wait_for_group(process: subprocess.Popen[bytes], pending: list[int], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while len(pending) == 1 and time.monotonic() < deadline:
        process.poll()  # Reap the leader before probing the remaining group.
        if not _send(process.pid, 0):
            return True
        time.sleep(_POLL)
    return False


def _stop(process: subprocess.Popen[bytes], pending: list[int]) -> None:
    # Make can exit before a simulator finishes flushing waveforms or releasing licenses.
    group = process.pid
    # A closed task terminal must not interrupt cleanup.
    with suppress(OSError):
        print("Stopping simulation. Press Ctrl+C again to force quit.", file=sys.stderr)
    stages = [(signal.SIGTERM, _TERMINATE)]
    if pending[0] == signal.SIGINT:
        stages.insert(0, (signal.SIGINT, _GRACE))
    for signum, timeout in stages:
        if not _send(group, signum) or _wait_for_group(process, pending, timeout):
            return
        if len(pending) > 1:
            break
    _send(group, signal.SIGKILL)
    with suppress(OSError):
        print("Forced simulation shutdown.", file=sys.stderr)


def _run_group(command: list[str], folder: Path) -> int:
    # Register before spawning so a signal during Popen cannot orphan the new session.
    with (
        _interrupts() as pending,
        subprocess.Popen(command, cwd=folder, start_new_session=True) as process,  # noqa: S603
    ):
        while not pending and process.poll() is None:
            time.sleep(_POLL)
        if pending:
            _stop(process, pending)
        code = process.wait()
    if pending:
        raise ToolInterrupted(pending[0])
    return code


def run_command(command: list[str], folder: Path) -> None:
    """Inherit terminal streams and keep signal handling scoped to the CLI invocation."""
    if os.name == "posix" and threading.current_thread() is threading.main_thread():
        code = _run_group(command, folder)
    else:
        code = subprocess.run(command, cwd=folder, check=False).returncode  # noqa: S603
    if code:
        raise RuntimeError(f"{command[0]} exited with status {code}")
