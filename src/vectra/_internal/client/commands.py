"""Conan session settings, in-process command execution and error mapping."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from contextlib import ExitStack
from functools import cache
from pathlib import Path
from typing import Protocol, TypedDict, cast

from conan.api.conan_api import ConanAPI  # type: ignore[import-untyped]
from conan.api.model import ListPattern  # type: ignore[import-untyped]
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
from ..types import NativeBinaryReference, NativeGraph, NativePackage, NativeReference
from .output import conan_detail, conan_output

_MISSING_REFERENCE = (ConanReferenceDoesNotExistInDB, NotFoundException)


class _Commands(Protocol):
    def run(self, cmd: list[str], raise_on_errors: bool) -> object: ...


class _Remote(Protocol):
    name: str


class _Remotes(Protocol):
    def list(self, pattern: str | None = None) -> list[_Remote]: ...


class _WorkspaceEntry(TypedDict):
    path: str
    conanfile: NativePackage


class _Workspace(Protocol):
    _folder: str | None
    _ws: object
    packages: Callable[[], dict[NativeReference, _WorkspaceEntry] | None]

    def enable(self, value: bool) -> None: ...

    def open(self, ref: str, remotes: list[_Remote], *, cwd: str, folder: str) -> str: ...


class _Local(Protocol):
    def editable_list(self) -> Mapping[NativeReference, object]: ...


class _Config(Protocol):
    def get(self, name: str, default: str) -> str: ...


class _PackageList(Protocol):
    def items(self) -> Iterable[tuple[NativeReference, Mapping[NativeBinaryReference, object]]]: ...


class _List(Protocol):
    def select(self, pattern: ListPattern, *, remote: _Remote | None) -> _PackageList: ...


class _Profiles(Protocol):
    def get_default_host(self) -> str: ...

    def get_default_build(self) -> str: ...


class _API(Protocol):
    command: _Commands
    remotes: _Remotes
    workspace: _Workspace
    local: _Local
    config: _Config
    list: _List
    profiles: _Profiles

    @property
    def home_folder(self) -> str: ...


class ConanCommands:
    """Use one Conan home and remote for the lifetime of a Vectra client."""

    def __init__(self, home: Path | None, remote: str | None, timeout: float) -> None:
        try:
            folder = str(home.expanduser().resolve()) if home is not None else None
            with conan_output():
                api = cast(_API, ConanAPI(cache_folder=folder))
            self.home = Path(api.home_folder).resolve()
        except (ConanException, OSError, ValueError) as error:
            requested = f" at {home}" if home is not None else ""
            raise CatalogError(
                f"Could not initialize the Conan client home{requested}: {conan_detail(error)}"
            ) from error
        self.remote = self._configured_remote(api, remote)
        self.timeout = timeout

    @property
    def cache_directory(self) -> Path:
        try:
            with conan_output():
                storage = self._api().config.get(
                    "core.cache:storage_path", default=str(self.home / "p")
                )
            return Path(storage).expanduser().resolve()
        except (ConanException, OSError) as error:
            raise CatalogError(
                f"Could not locate package storage: {conan_detail(error)}"
            ) from error

    @property
    def source_args(self) -> tuple[str, ...]:
        return ("--remote", self.remote) if self.remote else ("--no-remote",)

    def run(self, *arguments: str, workspace: Path | None = None) -> object:
        """Run a command without spawning Conan or changing environment/cwd."""
        try:
            return self._execute(arguments, workspace=workspace)
        except GraphConflictError as exc:
            raise Conflict(f"Dependency requirements conflict: {conan_detail(exc)}") from exc
        except GraphLoopError as exc:
            raise InvalidPackage(f"Dependency graph contains a cycle: {conan_detail(exc)}") from exc
        except CatalogError:
            raise
        except Exception as exc:
            # Native commands can also report failures using regular Python exceptions.
            raise self._command_error(arguments, exc) from exc

    def _command_error(self, arguments: tuple[str, ...], error: Exception) -> CatalogError:
        message = conan_detail(error)
        native_missing = isinstance(error, _MISSING_REFERENCE) or (
            isinstance(error, GraphMissingError)
            and isinstance(error.__cause__ or error.__context__, _MISSING_REFERENCE)
        )
        download_missing = (
            arguments[0] == "download"
            and message.startswith(("Recipe revision '", "Package ID '", "Package revision '"))
            and message.endswith("' not found")
        )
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
        return CatalogError(
            f"Could not {operation}: {message}" if message else f"Could not {operation}"
        )

    @property
    def _core_config(self) -> tuple[str, str]:
        return "core:non_interactive=True", f"core.net.http:timeout={self.timeout}"

    def _api(self, workspace: Path | None = None, *, configure: bool = False) -> _API:
        conan = ConanAPI(cache_folder=str(self.home))
        if configure:
            conan._api_helpers.set_core_confs(self._core_config)
        if workspace is not None:
            # Conan 2.35 discovers workspaces only from cwd; bind an explicit path here.
            conan.workspace._folder = str(workspace)
            conan.workspace._ws = _load_workspace(str(workspace), conan)
        return cast(_API, conan)

    def _execute(self, arguments: tuple[str, ...], *, workspace: Path | None = None) -> object:
        with conan_output() as verbosity, ExitStack() as cleanup:
            conan = self._api(workspace)
            if arguments[:2] == ("graph", "info") and conan.workspace._folder is not None:
                # Conan reads the same workspace to load the consumer and then its dependencies.
                packages = conan.workspace.packages
                cleanup.callback(setattr, conan.workspace, "packages", packages)
                conan.workspace.packages = cache(packages)
            if arguments[:2] == ("lock", "create"):
                _check_lock_editables(conan)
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
                f"Could not inspect Conan recipe {path}: {conan_detail(exc)}"
            ) from exc

    def require_remote(self) -> str:
        if self.remote is None:
            raise CatalogError("Publish requires a configured registry remote")
        return self.remote

    def _configured_remote(self, api: _API, requested: str | None) -> str | None:
        if requested is not None:
            return requested
        try:
            with conan_output():
                remotes = api.remotes.list()
        except (ConanException, OSError) as exc:
            raise CatalogError(
                f"Could not read registry configuration in {self.home}: {conan_detail(exc)}"
            ) from exc
        if len(remotes) > 1:
            names = ", ".join(remote.name for remote in remotes)
            raise CatalogError(f"Multiple enabled registry remotes ({names}); specify remote=...")
        return remotes[0].name if remotes else None


def _check_command_result(result: Mapping[str, object]) -> None:
    if "graph" in result:
        cast(NativeGraph, result["graph"]).report_graph_error()
    error = result.get("conan_error")
    if isinstance(error, Exception):
        raise error
    if error:
        raise ConanException(str(error))


def _log_default_profiles(profiles: _Profiles, arguments: tuple[str, ...]) -> None:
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


def _check_lock_editables(conan: _API) -> None:
    editables = {*conan.local.editable_list(), *(conan.workspace.packages() or ())}
    if editables:
        names = ", ".join(sorted(ref.repr_notime() for ref in editables))
        raise InvalidPackage(
            f"Cannot create a release lockfile while Conan editable packages are active: {names}. "
            "Use the existing lockfile or run 'lock' without active editable packages."
        )
