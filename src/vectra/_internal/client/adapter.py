"""Resolve graphs and manage Conan packages through the shared command adapter."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, cast

from conan.api.output import ConanOutput  # type: ignore[import-untyped]
from conan.api.subapi.lockfile import LockfileAPI  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]

from ...api.errors import CatalogError, NotFound
from ..types import NativeGraph, NativePackage, NativeReference, declared_requirements
from . import registry, workspace
from .commands import ConanCommands

if TYPE_CHECKING:
    from ...api.records import Ref
    from ..recipe import Repository


def _require_args(references: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(argument for reference in references for argument in ("--requires", reference))


class ConanClient(ConanCommands):
    """Conan operations shared by catalog, package graph and workspace callers."""

    def index(self, pattern: str) -> dict[str, registry.RecipeRevisions]:
        source = ("--remote", self.remote) if self.remote else ()
        return registry.recipe_index(self.run("list", pattern, *source))

    def binary_references(self, reference: Ref) -> tuple[str, ...]:
        return registry.binary_references(self, reference)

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

    def editable(self, reference: str) -> NativePackage | None:
        return workspace.editable(self, reference)

    def open_sources(self, reference: str, destination: Path) -> None:
        workspace.open_sources(self, reference, destination)

    def check_checkout(self, directory: Path, repository: Repository, recipe_file: Path) -> None:
        workspace.check_checkout(self, directory, repository, recipe_file)

    def workspace_members(self, directory: Path) -> dict[str, Path]:
        return workspace.workspace_members(self, directory)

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

    def upload(self, reference: str) -> None:
        self.run("upload", reference, "--remote", self.require_remote(), "--confirm")
