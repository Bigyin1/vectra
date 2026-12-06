"""Conan session settings, in-process command execution and error mapping."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Protocol, TypedDict, cast

from conan.api.conan_api import ConanAPI  # type: ignore[import-untyped]
from conan.api.model import ListPattern  # type: ignore[import-untyped]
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

    def enable(self, value: bool) -> None: ...

    def packages(self) -> dict[NativeReference, _WorkspaceEntry] | None: ...

    def open(self, ref: str, remotes: list[_Remote], *, cwd: str, folder: str) -> str: ...


class _Config(Protocol):
    def get(self, name: str, default: str) -> str: ...


class _PackageList(Protocol):
    def items(self) -> Iterable[tuple[NativeReference, Mapping[NativeBinaryReference, object]]]: ...


class _List(Protocol):
    def select(self, pattern: ListPattern, *, remote: _Remote | None) -> _PackageList: ...


class _API(Protocol):
    command: _Commands
    remotes: _Remotes
    workspace: _Workspace
    config: _Config
    list: _List

    @property
    def home_folder(self) -> str: ...


class ConanCommands:
    """Use one Conan home and remote for the lifetime of a Vectra client."""

    def __init__(self, home: Path | None, remote: str | None, timeout: float) -> None:
        if home is not None:
            self.home = home.expanduser().resolve()
        else:
            try:
                self.home = Path(cast(_API, ConanAPI()).home_folder).resolve()
            except (ConanException, OSError) as error:
                raise CatalogError("Could not locate the client home directory") from error
        self.remote = self._configured_remote(remote)
        self.timeout = timeout

    @property
    def cache_directory(self) -> Path:
        try:
            storage = self._api().config.get(
                "core.cache:storage_path", default=str(self.home / "p")
            )
            return Path(storage).expanduser().resolve()
        except (ConanException, OSError) as error:
            raise CatalogError("Could not locate package storage") from error

    @property
    def source_args(self) -> tuple[str, ...]:
        return ("--remote", self.remote) if self.remote else ("--no-remote",)

    def run(self, *arguments: str, workspace: Path | None = None) -> object:
        """Run a command without spawning Conan or changing environment/cwd."""
        try:
            return self._execute(arguments, workspace=workspace)
        except GraphConflictError as exc:
            raise Conflict("Dependency requirements conflict") from exc
        except GraphLoopError as exc:
            raise InvalidPackage("Dependency graph contains a cycle") from exc
        except (ConanException, OSError) as exc:
            raise self._command_error(arguments, exc) from exc

    def _command_error(self, arguments: tuple[str, ...], error: Exception) -> CatalogError:
        message = str(error)
        if message.startswith("Lockfile doesn't exist:"):
            return InvalidPackage(message)
        if "not in lockfile" in message:
            return InvalidPackage("Recipe dependency is absent from its lockfile")
        if "Duplicated requirement:" in message:
            return InvalidPackage("Duplicate dependency")
        if "not found" in message.lower():
            return NotFound("A required package is unavailable")
        operation = {
            "graph": "resolve dependencies; check the package requirements and profile",
            "install": "retrieve package contents",
            "download": "retrieve package metadata",
            "upload": "publish the package",
            "list": "search the package registry",
            "export-pkg": "prepare the package",
            "export": "prepare package metadata",
            "lock": "create the dependency lockfile",
            "cache": "locate cached package data",
            "workspace": "update the workspace",
        }.get(arguments[0], "complete the requested package operation")
        return CatalogError(f"Could not {operation}")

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
        conan = self._api(workspace)
        Cli(conan).add_commands()
        try:
            result = conan.command.run(
                [
                    *arguments,
                    "-vquiet",
                    "-cc",
                    self._core_config[0],
                    "-cc",
                    self._core_config[1],
                ],
                raise_on_errors=False,
            )
        except (NotFoundException, ConanReferenceDoesNotExistInDB) as exc:
            raise NotFound("A required package is unavailable") from exc
        if isinstance(result, Mapping):
            if "graph" in result:
                self._check_graph(cast(NativeGraph, result["graph"]))
            if result.get("conan_error") is not None:
                raise ConanException(str(result["conan_error"]))
        return result

    def _check_graph(self, graph: NativeGraph) -> None:
        try:
            graph.report_graph_error()
        except GraphMissingError as exc:
            if isinstance(exc.__context__, (NotFoundException, ConanReferenceDoesNotExistInDB)):
                raise NotFound("A required package is unavailable") from exc
            if "not found" in exc.missing_error.lower():
                raise NotFound("A required package is unavailable") from exc
            raise

    def inspect_recipe(self, path: Path) -> NativePackage:
        """Load a Conan recipe without resolving its dependencies."""
        try:
            api = ConanAPI(cache_folder=str(self.home))
            return cast(NativePackage, api.local.inspect(str(path), remotes=[], lockfile=None))
        except (ConanException, OSError) as exc:
            raise CatalogError(f"Could not inspect Conan recipe {path}: {exc}") from exc

    def require_remote(self) -> str:
        if self.remote is None:
            raise CatalogError("Publish requires a configured registry remote")
        return self.remote

    def _configured_remote(self, requested: str | None) -> str | None:
        if requested is not None:
            return requested
        try:
            remotes = cast(_API, ConanAPI(cache_folder=str(self.home))).remotes.list()
        except (ConanException, OSError) as exc:
            raise CatalogError("Could not read registry configuration") from exc
        if len(remotes) > 1:
            names = ", ".join(remote.name for remote in remotes)
            raise CatalogError(f"Multiple enabled registry remotes ({names}); specify remote=...")
        return remotes[0].name if remotes else None
