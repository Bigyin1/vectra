"""Resolve graphs and manage Conan packages through the shared command adapter."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import cast

from conan.api.model import PkgReference, RecipeReference  # type: ignore[import-untyped]

from ..errors import NotFound
from .commands import ConanCommands
from .graph import test_requirement_args
from .output import conan_output
from .types import NativeGraph, declared_requirements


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

    def cache_path(self, reference: str, *, source: bool = False) -> Path:
        try:
            with conan_output():
                cache = self.api().cache
                if source:
                    return Path(cache.source_path(RecipeReference.loads(reference)))
                if ":" in reference:
                    return Path(cache.package_path(PkgReference.loads(reference)))
                return Path(cache.export_path(RecipeReference.loads(reference)))
        except Exception as error:
            raise self._command_error(("cache", "path", reference), error) from error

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
        graph = self._run_graph(
            "graph",
            "info",
            "--conf:host",
            "*:tools.build:download_source=False",
            *consumer,
            dev=dev,
            lockfile=lockfile,
            update=update,
        )
        if not update and lockfile is None and self.remote and self._floating_requirements(graph):
            # A pinned recipe can still depend on packages without a pinned revision.
            return self.graph(path, requires=requires, update=True, dev=dev)
        return graph

    def _floating_requirements(self, graph: NativeGraph) -> bool:
        return any(
            "#" not in reference
            for node in graph.nodes
            if node.conanfile.context == "host"
            for reference in declared_requirements(node.conanfile)
        )

    def export_package(
        self, path: Path, *, lockfile: Path | None = None, output: Path | None = None
    ) -> NativeGraph:
        return self._run_graph(
            "export-pkg",
            str(path),
            *(("--output-folder", str(output)) if output is not None else ()),
            "--test-folder=",
            "--skip-binaries",
            lockfile=lockfile,
        )

    def install(  # noqa: PLR0913 - Independent native install options.
        self,
        path: Path | None = None,
        *,
        requires: tuple[str, ...] = (),
        lockfile: Path | None = None,
        update: bool = False,
        sources: bool = True,
        dev: bool = False,
    ) -> NativeGraph:
        """Resolve and install the original consumer, leaving options and caching to Conan."""
        consumer = (str(path),) if path is not None else _require_args(requires)
        return self._run_graph(
            "install",
            *consumer,
            "--build=never",
            "--conf:host",
            f"*:tools.build:download_source={sources}",
            "--envs-generation=false",
            dev=dev,
            lockfile=lockfile,
            update=update,
        )

    def _run_graph(
        self, *args: str, lockfile: Path | None, update: bool = False, dev: bool = False
    ) -> NativeGraph:
        result = self.run(
            *args,
            *test_requirement_args(dev=dev),
            "--lockfile",
            str(lockfile.expanduser().absolute()) if lockfile is not None else "",
            *(("--update",) if update else ()),
            *self.source_args,
        )
        return cast(Mapping[str, NativeGraph], result)["graph"]

    def upload(self, reference: str) -> None:
        self.run("upload", reference, "--remote", self.require_remote(), "--confirm")
