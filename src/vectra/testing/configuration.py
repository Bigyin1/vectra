"""Explicit Conan setup for disposable examples and tests, without modifying user configuration."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from conan.api.conan_api import ConanAPI  # type: ignore[import-untyped]
from conan.cli.cli import Cli  # type: ignore[import-untyped]

if TYPE_CHECKING:
    from .server import LocalServer


__all__ = ["configured_home"]


def configured_home(home: Path) -> Path:
    """Prepare an owned cache with a normal default profile and no public remotes."""
    _prepare_home(home)
    return home


def _prepare_home(home: Path) -> ConanAPI:
    new_remotes = not (home / "remotes.json").exists()
    api = ConanAPI(cache_folder=str(home.resolve()))
    if new_remotes:
        api.remotes.disable("*")
    profiles = home / "profiles"
    profiles.mkdir(exist_ok=True)
    profile = profiles / "default"
    if not profile.exists():
        profile.write_text(api.profiles.detect().dumps())
    return api


def configure_client(home: Path, server: LocalServer, *, local_sources: bool) -> Path:
    """Connect an isolated Conan home to the test server."""
    api = _prepare_home(home)
    Cli(api).add_commands()
    current = next((remote for remote in api.remotes.list() if remote.name == server.remote), None)
    if current is not None and current.url != server.url:
        raise ValueError(f"Test remote {server.remote!r} already points at another server")
    if current is None:
        api.command.run(["remote", "add", server.remote, server.url, "-vquiet"])
    _configure_sources(home, local_sources)
    api.command.run(
        [
            "remote",
            "login",
            server.remote,
            "test",
            "--password",
            server.password,
            "-vquiet",
            "-cc",
            "core:non_interactive=True",
        ]
    )

    return home


def _configure_sources(home: Path, enabled: bool) -> None:
    path = home / "global.conf"
    lines = path.read_text().splitlines(keepends=True) if path.exists() else []
    lines = [line for line in lines if line.partition("=")[0].strip() != "core.scm:local_url"]
    content = "".join(lines)
    if content and not content.endswith("\n"):
        content += "\n"
    value = "allow" if enabled else "block"
    path.write_text(content + f"core.scm:local_url={value}\n")
