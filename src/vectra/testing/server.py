"""Owned local Conan server for development examples and integration tests.

All server state and credentials belong to the caller-provided directory.
Install ``vectra[testing]`` to provide the server executable.
"""

from __future__ import annotations

import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from .configuration import configure_client


@dataclass
class LocalServer:
    url: str
    password: str = field(repr=False)
    remote: str = "catalog-test"
    root: Path | None = field(default=None, repr=False, compare=False)
    _process: subprocess.Popen[str] | None = field(
        default=None, init=False, repr=False, compare=False
    )

    @property
    def log_path(self) -> Path | None:
        return self.root / "server.log" if self.root is not None else None

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def start(self) -> None:
        """Start the owned server using its existing configuration and data."""
        if self.running:
            return
        if self.root is None or self.log_path is None:
            raise ValueError("Only a server created by local_server() can be started")
        executable = Path(sys.executable).parent / "conan_server"
        if not executable.is_file():
            raise RuntimeError("Install vectra[testing] to run a local Conan server")
        with self.log_path.open("w+") as log:
            self._process = subprocess.Popen(  # noqa: S603 - owned executable/configuration
                [str(executable), "--server_dir", str(self.root)],
                stdout=log,
                stderr=log,
                text=True,
            )
        try:
            _wait_for_server(self, self._process, self.log_path)
        except BaseException:
            # Also stop the owned child if startup is interrupted by the caller.
            self.stop()
            raise

    def stop(self) -> None:
        """Stop and reap the child; repeated calls are harmless."""
        process, self._process = self._process, None
        if process is None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    def restart(self) -> None:
        """Restart with the same URL, credentials and stored packages."""
        self.stop()
        self.start()

    def configure(self, home: Path, *, local_sources: bool = True) -> Path:
        """Configure an owned cache with local Git URLs enabled by default for tests."""
        return configure_client(home, self, local_sources=local_sources)


def _server_config(root: Path, port: int, password: str) -> str:
    return (
        "[server]\n"
        f"jwt_secret: {secrets.token_hex(32)}\njwt_expire_minutes: 120\nssl_enabled: False\n"
        f"port: {port}\npublic_port: {port}\nhost_name: 127.0.0.1\n"
        "authorize_timeout: 1800\ndisk_authorize_timeout: 1800\n"
        f"updown_secret: {secrets.token_hex(32)}\ndisk_storage_path: {root / 'data'}\n"
        "[write_permissions]\n*/*@*/*: test\n[read_permissions]\n*/*@*/*: *\n"
        f"[users]\ntest: {password}\n"
    )


class _PortInUse(RuntimeError):
    """Another process bound the selected port before the child server did."""


def _wait_for_server(server: LocalServer, process: subprocess.Popen[str], log: Path) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            with urlopen(server.url + "/v2/ping", timeout=0.5) as response:  # noqa: S310 - loopback
                status = response.status
            if status == HTTPStatus.OK:
                return
        except (URLError, TimeoutError):  # noqa: PERF203 - Startup polling retries connection errors.
            if process.poll() is not None:
                break
            time.sleep(0.05)
    output = log.read_text()
    if "Address already in use" in output:
        raise _PortInUse(output)
    raise RuntimeError(f"Conan test server did not become ready: {output}")


@contextmanager
def local_server(root: Path) -> Iterator[LocalServer]:
    """Retry port handoff collisions; propagate other startup and caller errors."""
    for _ in range(3):
        with ExitStack() as resources:
            try:
                server = resources.enter_context(_start_server(root))
            except _PortInUse:
                continue
            yield server
            return
    raise RuntimeError(
        f"Conan test server could not bind a port: {(root / 'server.log').read_text()}"
    )


@contextmanager
def _start_server(root: Path) -> Iterator[LocalServer]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    root.mkdir(parents=True, exist_ok=True)
    server = LocalServer(f"http://127.0.0.1:{port}", secrets.token_hex(16), root=root)
    (root / "server.conf").write_text(_server_config(root, port, server.password))
    try:
        server.start()
        yield server
    finally:
        server.stop()
