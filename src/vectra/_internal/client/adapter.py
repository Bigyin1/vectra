"""Resolve graphs and manage Conan packages through the shared command adapter."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, cast

from conan.api.model import RecipeReference  # type: ignore[import-untyped]
from conan.api.subapi.lockfile import LockfileAPI  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]

from ...api.errors import CatalogError, InvalidPackage, NotFound
from ..types import NativeGraph, NativePackage, declared_requirements
from . import registry, workspace
from .commands import ConanCommands
from .output import conan_detail, conan_output

if TYPE_CHECKING:
    from ..recipe import Repository


def _require_args(references: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(argument for reference in references for argument in ("--requires", reference))


def _unpinned_references(path: Path) -> set[str]:
    lockfile = LockfileAPI.get_lockfile(lockfile=str(path))
    contents = lockfile.serialize()
    unpinned = set()
    for group in ("requires", "build_requires", "python_requires", "config_requires"):
        for entry in contents.get(group, ()):
            reference = RecipeReference.loads(entry if isinstance(entry, str) else entry[0])
            if not reference.revision:
                unpinned.add(reference.repr_notime())
    return unpinned


class ConanClient(ConanCommands):
    """Conan operations shared by catalog, package graph and workspace callers."""

    def list_packages(self, pattern: str) -> dict[str, tuple[str, ...]]:
        return registry.list_packages(self, pattern)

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

    def create_lockfile(self, recipe: Path, *, update: bool = False) -> Path:
        """Resolve the recipe afresh and write its native lockfile alongside it."""
        output = recipe.with_name("conan.lock")
        self.run(
            "lock",
            "create",
            str(recipe),
            "--lockfile=",
            "--lockfile-out",
            str(output),
            *(("--update",) if update else ()),
            *self.source_args,
        )
        return output

    def validate_release_lockfile(self, path: Path) -> None:
        """Reject dependency entries without a concrete recipe revision."""
        try:
            with conan_output():
                unpinned = _unpinned_references(path)
        except (ConanException, OSError) as error:
            raise InvalidPackage(
                f"Invalid release lockfile {path}: {conan_detail(error)}"
            ) from error
        if unpinned:
            refs = ", ".join(sorted(unpinned))
            raise InvalidPackage(
                f"Release lockfile {path} has dependencies without recipe revisions: {refs}. "
                "Run 'lock' without active editable packages before publishing."
            )

    def save_lockfile(self, graph: NativeGraph, output: Path) -> None:
        """Let Conan create an opaque lockfile from an already resolved graph."""
        try:
            with conan_output():
                lockfile = LockfileAPI.update_lockfile(None, graph, clean=True)
                LockfileAPI.save_lockfile(lockfile, str(output))
        except (ConanException, OSError) as error:
            raise CatalogError(
                f"Could not save dependency lockfile {output}: {conan_detail(error)}"
            ) from error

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
        options: tuple[str, ...] = (),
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
                *(flag for option in options for flag in ("-o:h", option)),
                *self.source_args,
            ),
        )
        return cast(NativeGraph, result["graph"])

    def upload(self, reference: str) -> None:
        self.run("upload", reference, "--remote", self.require_remote(), "--confirm")
