"""Conan 2.35 command API boundary, including native graph results.

Conan ships no typing metadata. Untyped imports and runtime casts are confined
to this adapter and the protocols describing its actual return objects.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Protocol, TypedDict, cast

from conan.api.conan_api import ConanAPI  # type: ignore[import-untyped]
from conan.api.model import ListPattern  # type: ignore[import-untyped]
from conan.api.output import ConanOutput  # type: ignore[import-untyped]
from conan.api.subapi.lockfile import LockfileAPI  # type: ignore[import-untyped]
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
from conan.tools.scm import Git  # type: ignore[import-untyped]
from pydantic import BaseModel, Field, RootModel, ValidationError

from ..api.errors import CatalogError, Conflict, InvalidPackage, NotFound
from ..api.records import Ref
from .recipe import Repository
from .types import (
    NativeBinaryReference,
    NativeGraph,
    NativePackage,
    NativeReference,
    declared_requirements,
)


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
    def select(self, pattern: ListPattern, *, remote: _Remote) -> _PackageList: ...


class _API(Protocol):
    command: _Commands
    remotes: _Remotes
    workspace: _Workspace
    config: _Config
    list: _List

    @property
    def home_folder(self) -> str: ...


class RecipeRevisions(BaseModel):
    revisions: dict[str, object] = Field(default_factory=dict)


class RecipeIndex(RootModel[dict[str, dict[str, RecipeRevisions | str]]]):
    pass


def _require_args(references: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(argument for reference in references for argument in ("--requires", reference))


class ConanClient:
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

    def editable(self, reference: str) -> NativePackage | None:
        """Ask Conan whether the current workspace supplies this package."""
        logical = reference.split("#", 1)[0]
        try:
            packages = self._api().workspace.packages() or {}
            return next(
                (entry["conanfile"] for ref, entry in packages.items() if str(ref) == logical), None
            )
        except (ConanException, OSError) as error:
            raise CatalogError("Could not inspect working packages") from error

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

    def _api(self, workspace: Path | None = None) -> _API:
        conan = ConanAPI(cache_folder=str(self.home))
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
                    "core:non_interactive=True",
                    "-cc",
                    f"core.net.http:timeout={self.timeout}",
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

    def index(self, pattern: str) -> dict[str, RecipeRevisions]:
        source = ("--remote", self.remote) if self.remote else ()
        result = cast(Mapping[str, object], self.run("list", pattern, *source))
        try:
            groups = RecipeIndex.model_validate(result["results"]).root
        except (ValidationError, KeyError) as exc:
            raise CatalogError("Conan returned an invalid recipe index") from exc
        entries: dict[str, RecipeRevisions] = {}
        for group in groups.values():
            if "error" in group:
                raise CatalogError("Could not search the package registry")
            entries.update(
                (key, value) for key, value in group.items() if isinstance(value, RecipeRevisions)
            )
        return entries

    def binary_references(self, reference: Ref) -> tuple[str, ...]:
        """List the native binary revisions for one exact recipe in the registry."""
        try:
            api = self._api()
            remotes = api.remotes.list(self.require_remote())
            if not remotes:
                raise CatalogError("The configured registry remote is unavailable")
            # A missing exact revision is an error in Conan's list pattern. Match
            # by prefix and check equality so the first publication can proceed.
            packages = api.list.select(ListPattern(f"{reference}*:*#*"), remote=remotes[0])
            return tuple(
                binary.repr_notime()
                for recipe, revisions in packages.items()
                if recipe.repr_notime() == str(reference)
                for binary in revisions
            )
        except (NotFoundException, ConanReferenceDoesNotExistInDB):
            return ()
        except (ConanException, OSError) as exc:
            raise CatalogError(f"Could not list binary revisions for {reference}") from exc

    def download_recipe(self, reference: str) -> Path:
        """Use the cached exact revision, downloading only when it is absent."""
        return self._download(reference, "--only-recipe")

    def download_binary(self, reference: str) -> Path:
        """Fetch a selected binary without installing its dependencies."""
        return self._download(reference)

    def _download(self, reference: str, *options: str) -> Path:
        try:
            return self.cache_path(reference)
        except NotFound:
            if self.remote is None:
                raise
        self.run("download", reference, *options, "--remote", self.remote)
        return self.cache_path(reference)

    def cache_path(self, reference: str) -> Path:
        result = self.run("cache", "path", reference)
        if not isinstance(result, str):
            raise CatalogError("Conan returned an invalid cache path")
        return Path(result)

    def graph(
        self,
        path: Path | None = None,
        *,
        requires: tuple[str, ...] = (),
        lockfile: Path | None = None,
        update: bool = False,
    ) -> NativeGraph:
        consumer = (str(path),) if path is not None else _require_args(requires)
        if not consumer:
            consumer = (str(Path(__file__).with_name("empty_consumer.txt")),)
        result = cast(
            Mapping[str, object],
            self.run(
                "graph",
                "info",
                "--conf:host",
                "*:tools.build:download_source=False",
                *consumer,
                "--lockfile",
                str(lockfile) if lockfile is not None else "",
                *(("--update",) if update else ()),
                *self.source_args,
            ),
        )
        graph = cast(NativeGraph, result["graph"])
        if not update and lockfile is None and self.remote and self._floating_requirements(graph):
            # A pinned recipe can still depend on packages without a pinned revision.
            return self.graph(path, requires=requires, update=True)
        return graph

    def _floating_requirements(self, graph: NativeGraph) -> bool:
        return any(
            "#" not in reference
            for node in graph.nodes
            for reference in declared_requirements(node.conanfile)
        )

    def inspect_recipe(self, path: Path) -> NativePackage:
        """Load a Conan recipe without resolving its dependencies."""
        try:
            api = ConanAPI(cache_folder=str(self.home))
            return cast(NativePackage, api.local.inspect(str(path), remotes=[], lockfile=None))
        except (ConanException, OSError) as exc:
            raise CatalogError(f"Could not inspect Conan recipe {path}: {exc}") from exc

    def open_sources(self, reference: str, destination: Path) -> None:
        """Use Conan's workspace SCM checkout directly, without installing cache sources."""
        try:
            conan = self._api()
            remotes = conan.remotes.list(self.remote) if self.remote is not None else []
            destination.parent.mkdir(parents=True, exist_ok=True)
            conan.workspace.enable(False)
            conan.workspace.open(
                reference,
                remotes,
                cwd=str(destination.parent),
                folder=str(destination),
            )
        except (ConanException, OSError) as error:
            raise CatalogError(f"Could not obtain repository sources for {reference}") from error

    def check_checkout(self, directory: Path, repository: Repository, recipe_file: Path) -> None:
        """Verify an existing checkout while allowing local file edits."""
        try:
            git = Git(self.inspect_recipe(recipe_file), str(directory))
            if (
                Path(git.get_repo_root()).resolve() == directory
                and git.get_remote_url() == repository.url
                and git.get_commit(repository=True) == repository.commit
            ):
                return
        except (CatalogError, ConanException, OSError) as exc:
            raise CatalogError(f"Could not obtain repository sources in {directory}") from exc
        raise Conflict(
            f"Could not obtain repository sources: Git remote or commit differs in {directory}"
        )

    def workspace_members(self, directory: Path) -> dict[str, Path]:
        try:
            packages = self._api(directory).workspace.packages() or {}
        except (ConanException, OSError) as error:
            raise CatalogError("Could not read the workspace") from error
        return {ref.repr_notime(): Path(entry["path"]).parent for ref, entry in packages.items()}

    def create_lockfile(self, directory: Path) -> None:
        self.run(
            "lock",
            "create",
            str(directory / "conanfile.py"),
            "--lockfile",
            "",
            *(("--update",) if self.remote else ()),
            "--lockfile-out",
            str(directory / "conan.lock"),
            *self.source_args,
        )

    def save_lockfile(self, graph: NativeGraph, output: Path) -> None:
        """Let Conan create an opaque lockfile from an already resolved graph."""
        level = ConanOutput.get_output_level()
        try:
            ConanOutput.set_output_level(ConanOutput.valid_log_levels()["quiet"])
            lockfile = LockfileAPI.update_lockfile(None, graph, clean=True)
            LockfileAPI.save_lockfile(lockfile, str(output))
        except (ConanException, OSError) as error:
            raise CatalogError(f"Could not save dependency lockfile {output}") from error
        finally:
            ConanOutput.set_output_level(level)

    def export(self, directory: Path) -> str:
        result = cast(Mapping[str, object], self.run("export", str(directory), "--no-remote"))
        return cast(NativeReference, result["reference"]).repr_notime()

    def export_package(
        self, path: Path, *, lockfile: Path | None = None, output: Path | None = None
    ) -> NativeGraph:
        result = cast(
            Mapping[str, object],
            self.run(
                "export-pkg",
                str(path),
                *(("--output-folder", str(output)) if output is not None else ()),
                "--test-folder=",
                "--skip-binaries",
                "--lockfile",
                str(lockfile) if lockfile is not None else "",
                *self.source_args,
            ),
        )
        return cast(NativeGraph, result["graph"])

    def install(
        self,
        requires: tuple[str, ...],
        sources: Mapping[str, bool],
        *,
        lockfile: Path | None = None,
    ) -> NativeGraph:
        """Install selected references without generating consumer files."""
        source_args = tuple(
            argument
            for reference, enabled in sources.items()
            for argument in ("--conf:host", f"{reference}:tools.build:download_source={enabled}")
        )
        result = cast(
            Mapping[str, object],
            self.run(
                "install",
                *_require_args(requires),
                "--lockfile",
                str(lockfile) if lockfile is not None else "",
                "--build=never",
                "--conf:host",
                "*:tools.build:download_source=False",
                *source_args,
                "--envs-generation=false",
                *self.source_args,
            ),
        )
        return cast(NativeGraph, result["graph"])

    def require_remote(self) -> str:
        if self.remote is None:
            raise CatalogError("Publish requires a configured registry remote")
        return self.remote

    def upload(self, reference: str) -> None:
        self.run("upload", reference, "--remote", self.require_remote(), "--confirm")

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
