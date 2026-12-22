"""Conan session settings, in-process command execution and error mapping."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack
from itertools import pairwise
from pathlib import Path
from typing import Literal, cast

from conan.api.conan_api import ConanAPI  # type: ignore[import-untyped]
from conan.api.output import LEVEL_STATUS, ConanOutput  # type: ignore[import-untyped]
from conan.cli.cli import Cli  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]

from ...api.errors import CatalogError, Conflict, InvalidPackage, NotFound
from ..log_sections import error_detail
from .compat import (
    MISSING_REFERENCE,
    GraphConflictError,
    GraphLoopError,
    GraphMissingError,
    cache_workspace,
    configure_api,
)
from .lockfile import check_lock_editables
from .output import conan_output
from .types import NativeAPI, NativeGraph, NativePackage, NativeProfiles


class ConanCommands:
    """Use one Conan home and remote for the lifetime of a Vectra client."""

    def __init__(self, home: Path | None, remote: str | None, timeout: float) -> None:
        try:
            folder = str(home.expanduser().resolve()) if home is not None else None
            with conan_output():
                api = cast(NativeAPI, ConanAPI(cache_folder=folder))
            self.home = Path(api.home_folder).resolve()
        except (ConanException, OSError, ValueError) as error:
            requested = f" at {home}" if home is not None else ""
            raise CatalogError(
                f"Could not initialize the Conan client home{requested}: {error_detail(error)}"
            ) from error
        self.remote = self._configured_remote(api, remote)
        self.timeout = timeout

    @property
    def cache_directory(self) -> Path:
        try:
            with conan_output():
                storage = self.api().config.get(
                    "core.cache:storage_path", default=str(self.home / "p")
                )
            return Path(storage).expanduser().resolve()
        except (ConanException, OSError) as error:
            raise CatalogError(
                f"Could not locate package storage: {error_detail(error)}"
            ) from error

    @property
    def source_args(self) -> tuple[str, ...]:
        return ("--remote", self.remote) if self.remote else ("--no-remote",)

    def run(self, *arguments: str, workspace: Path | Literal[False] | None = None) -> object:
        """Run a command without spawning Conan or changing environment/cwd."""
        try:
            return self._execute(arguments, workspace=workspace)
        except GraphConflictError as exc:
            raise Conflict(f"Dependency requirements conflict: {error_detail(exc)}") from exc
        except GraphLoopError as exc:
            raise InvalidPackage(f"Dependency graph contains a cycle: {error_detail(exc)}") from exc
        except CatalogError:
            raise
        except Exception as exc:
            # Conan wraps exceptions raised by a working recipe's validate() hook.
            if arguments[0] in ("lock", "graph") and isinstance(exc.__context__, Conflict):
                raise Conflict(_command_detail(arguments, str(exc.__context__))) from exc
            # Native commands can also report failures using regular Python exceptions.
            raise self._command_error(arguments, exc) from exc

    def _command_error(self, arguments: tuple[str, ...], error: Exception) -> CatalogError:
        message = error_detail(error)
        native_missing = isinstance(error, MISSING_REFERENCE) or (
            isinstance(error, GraphMissingError)
            and isinstance(error.__cause__ or error.__context__, MISSING_REFERENCE)
        )
        download_missing = (
            arguments[0] == "download"
            and message.startswith(("Recipe revision '", "Package ID '", "Package revision '"))
            and message.endswith("' not found")
        )
        message = _command_detail(arguments, message)
        if native_missing or download_missing:
            return NotFound(f"A required package is unavailable: {message}")
        if message.startswith("Lockfile doesn't exist:"):
            return InvalidPackage(message)
        if "not in lockfile" in message:
            return InvalidPackage(f"Recipe dependency is absent from its lockfile: {message}")
        if "Duplicated requirement:" in message:
            return InvalidPackage(f"Duplicate dependency: {message}")
        operation = {
            "graph": "resolve dependencies",
            "install": "retrieve package contents",
            "download": "retrieve package metadata",
            "upload": "publish the package",
            "list": "search the package registry",
            "export-pkg": "prepare the package",
            "export": "prepare package metadata",
            "lock": "create the dependency lockfile",
            "cache": "locate cached package data",
            "workspace": "update the workspace",
        }.get(arguments[0], f"run Conan {arguments[0]}")
        return CatalogError(f"Could not {operation}: {message}")

    @property
    def _core_config(self) -> tuple[str, str]:
        return "core:non_interactive=True", f"core.net.http:timeout={self.timeout}"

    def api(
        self, workspace: Path | Literal[False] | None = None, *, configure: bool = False
    ) -> NativeAPI:
        conan = ConanAPI(cache_folder=str(self.home))
        configure_api(conan, workspace, self._core_config if configure else ())
        return cast(NativeAPI, conan)

    def _execute(
        self, arguments: tuple[str, ...], *, workspace: Path | Literal[False] | None = None
    ) -> object:
        with conan_output() as verbosity, ExitStack() as cleanup:
            conan = self.api(workspace)
            cleanup.enter_context(
                cache_workspace(conan, enabled=arguments[:2] == ("graph", "info"))
            )
            if arguments[:2] == ("lock", "create"):
                check_lock_editables(conan)
            _log_default_profiles(conan.profiles, arguments)
            Cli(conan).add_commands()
            result = conan.command.run(
                [
                    *arguments,
                    f"-v{verbosity}",
                    "-cc",
                    self._core_config[0],
                    "-cc",
                    self._core_config[1],
                ],
                raise_on_errors=False,
            )
        if isinstance(result, Mapping):
            _check_command_result(result)
        return result

    def inspect_recipe(self, path: Path) -> NativePackage:
        """Load a Conan recipe without resolving its dependencies."""
        try:
            with conan_output():
                return self.api().local.inspect(str(path), remotes=[], lockfile=None)
        except (ConanException, OSError) as exc:
            raise CatalogError(
                f"Could not inspect Conan recipe {path}: {error_detail(exc)}"
            ) from exc

    def require_remote(self) -> str:
        if self.remote is None:
            raise CatalogError("Publish requires a configured registry remote")
        return self.remote

    def _configured_remote(self, api: NativeAPI, requested: str | None) -> str | None:
        if requested is not None:
            return requested
        try:
            with conan_output():
                remotes = api.remotes.list()
        except (ConanException, OSError) as exc:
            raise CatalogError(
                f"Could not read registry configuration in {self.home}: {error_detail(exc)}"
            ) from exc
        if len(remotes) > 1:
            names = ", ".join(remote.name for remote in remotes)
            raise CatalogError(f"Multiple enabled registry remotes ({names}); specify remote=...")
        return remotes[0].name if remotes else None


def _command_detail(arguments: tuple[str, ...], message: str) -> str:
    """Add the requested refs or recipe without dumping the full command line."""
    match arguments:
        case ("download" | "upload", ref, *_) | ("cache", "path", ref, *_):
            return message if ref in message else f"{message}\nPackage: {ref}"
        case ("export-pkg", path, *_) | ("lock", "create", path, *_):
            return message if path in message else f"{message}\nRecipe: {path}"
        case ("workspace", _, path, *_):
            return message if path in message else f"{message}\nWorkspace input: {path}"
        case ("graph" | "install", *_):
            refs = [value for flag, value in pairwise(arguments) if flag == "--requires"]
            if refs and not any(ref in message for ref in refs):
                return f"{message}\nRequested packages: {', '.join(refs)}"
    return message


def command_graph(output: object) -> NativeGraph:
    """Decode Conan's common graph, install and export-pkg response."""
    if not isinstance(output, Mapping) or output.get("graph") is None:
        raise CatalogError("Conan did not return a dependency graph")
    return cast(NativeGraph, output["graph"])


def _check_command_result(result: Mapping[str, object]) -> None:
    if "graph" in result:
        command_graph(result).report_graph_error()
    error = result.get("conan_error")
    if isinstance(error, Exception):
        raise error
    if error:
        raise ConanException(str(error))


def _log_default_profiles(profiles: NativeProfiles, arguments: tuple[str, ...]) -> None:
    command = arguments[0]
    # Commands such as graph info and install already print the profiles they load.
    needs_profile_log = command == "export-pkg" or arguments[:2] == ("lock", "create")
    if not needs_profile_log or not ConanOutput.level_allowed(LEVEL_STATUS):
        return
    try:
        host = profiles.get_default_host()
        build = profiles.get_default_build()
    except ConanException:
        # Let the command report missing profiles in its native validation order.
        return
    ConanOutput(scope="vectra").status(f"Conan profiles for {command}: host={host}, build={build}")
