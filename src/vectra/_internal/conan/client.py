"""Resolve graphs and manage Conan packages through the shared command adapter."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from ...api.errors import CatalogError, NotFound
from .commands import ConanCommands, command_graph
from .lockfile import development_args
from .types import NativeGraph, declared_requirements, project_recipe


def _require_args(references: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(argument for reference in references for argument in ("--requires", reference))


class ConanClient(ConanCommands):
    """Conan operations shared by catalog, package graph and workspace callers."""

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
        dev: bool = False,
    ) -> NativeGraph:
        consumer = (str(path),) if path is not None else _require_args(requires)
        graph = command_graph(
            self.run(
                "graph",
                "info",
                "--conf:host",
                "*:tools.build:download_source=False",
                *consumer,
                *development_args(dev),
                "--lockfile",
                str(lockfile) if lockfile is not None else "",
                *(("--update",) if update else ()),
                *self.source_args,
            ),
        )
        if not update and lockfile is None and self.remote and self._floating_requirements(graph):
            # A pinned recipe can still depend on packages without a pinned revision.
            return self.graph(path, requires=requires, update=True, dev=dev)
        if project := project_recipe(graph.root.conanfile):
            project._check_pins(self, refresh=update)
        return graph

    def _floating_requirements(self, graph: NativeGraph) -> bool:
        return any(
            "#" not in reference
            for node in graph.nodes
            for reference in declared_requirements(node.conanfile)
        )

    def export_package(
        self,
        path: Path,
        *,
        lockfile: Path | None = None,
        output: Path | None = None,
        options: tuple[str, ...] = (),
    ) -> NativeGraph:
        return command_graph(
            self.run(
                "export-pkg",
                str(path),
                *(("--output-folder", str(output)) if output is not None else ()),
                "--test-folder=",
                "--skip-binaries",
                *(flag for option in options for flag in ("-o:h", option)),
                "--lockfile",
                str(lockfile) if lockfile is not None else "",
                *self.source_args,
            ),
        )

    def install(
        self,
        requires: tuple[str, ...],
        sources: Mapping[str, bool],
        *,
        lockfile: Path | None = None,
        options: tuple[str, ...] = (),
        pinned: bool = False,
    ) -> NativeGraph:
        """Install selected references without generating consumer files."""
        source_args = tuple(
            argument
            for reference, enabled in sources.items()
            for argument in ("--conf:host", f"{reference}:tools.build:download_source={enabled}")
        )
        arguments = (
            "install",
            *_require_args(requires),
            "--lockfile",
            str(lockfile) if lockfile is not None else "",
            "--build=never",
            "--conf:host",
            "*:tools.build:download_source=False",
            "--conf:host",
            "*:user.vectra:direct_install=True",
            *source_args,
            "--envs-generation=false",
            *(flag for option in options for flag in ("-o:h", option)),
            *self.source_args,
        )
        output = self.run(*arguments, workspace=False) if pinned else self.run(*arguments)
        return command_graph(output)

    def upload(self, reference: str) -> None:
        self.run("upload", reference, "--remote", self.require_remote(), "--confirm")
