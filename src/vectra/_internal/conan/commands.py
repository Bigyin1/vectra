"""Conan session settings, in-process command execution and error mapping."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack
from functools import cache
from itertools import pairwise
from pathlib import Path
from typing import Literal, cast

from conan.api.conan_api import ConanAPI  # type: ignore[import-untyped]
from conan.api.output import LEVEL_STATUS, ConanOutput  # type: ignore[import-untyped]
from conan.api.subapi.workspace import _load_workspace  # type: ignore[import-untyped]
from conan.cli.cli import Cli  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.internal.errors import (  # type: ignore[import-untyped]
    ConanReferenceDoesNotExistInDB,
    NotFoundException,
)
from conan.internal.graph.graph_error import (  # type: ignore[import-untyped]
    GraphConflictError,
    GraphLoopError,
    GraphMissingError,
)

from ...api.errors import CatalogError, Conflict, InvalidPackage, NotFound
from ..log_sections import error_detail
from .lockfile import check_lock_editables
from .output import conan_output
from .types import NativeAPI, NativeGraph, NativePackage, NativeProfiles

_MISSING_REFERENCE = (ConanReferenceDoesNotExistInDB, NotFoundException)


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
        native_missing = isinstance(error, _MISSING_REFERENCE) or (
            isinstance(error, GraphMissingError)
            and isinstance(error.__cause__ or error.__context__, _MISSING_REFERENCE)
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
        if configure:
            conan._api_helpers.set_core_confs(self._core_config)
        if workspace is False:
            conan.workspace.enable(False)
        elif workspace is not None:
            # Conan 2.35 discovers workspaces only from cwd; bind an explicit path here.
            conan.workspace._folder = str(workspace)
            conan.workspace._ws = _load_workspace(str(workspace), conan)
        return cast(NativeAPI, conan)

    def _execute(
        self, arguments: tuple[str, ...], *, workspace: Path | Literal[False] | None = None
    ) -> object:
        with conan_output() as verbosity, ExitStack() as cleanup:
            conan = self.api(workspace)
            if arguments[:2] == ("graph", "info") and conan.workspace._folder is not None:
                # Conan reads the same workspace to load the consumer and then its dependencies.
                packages = conan.workspace.packages
                cleanup.callback(setattr, conan.workspace, "packages", packages)
                conan.workspace.packages = cache(packages)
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
                api = ConanAPI(cache_folder=str(self.home))
                return cast(NativePackage, api.local.inspect(str(path), remotes=[], lockfile=None))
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


def _check_command_result(result: Mapping[str, object]) -> None:
    if "graph" in result:
        cast(NativeGraph, result["graph"]).report_graph_error()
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
