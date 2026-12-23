"""Resolve graphs and manage Conan packages through the shared command adapter."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from conan.errors import ConanException  # type: ignore[import-untyped]

from ...api.errors import CatalogError, InvalidPackage, NotFound
from ..log_sections import error_detail
from .commands import ConanCommands, command_graph
from .lockfile import development_args
from .output import conan_output
from .types import (
    NativeAPI,
    NativeGraph,
    NativeNode,
    NativePackage,
    _Remote,
    declared_requirements,
    missing_binary,
)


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
        consumer: Path | tuple[str, ...],
        *,
        lockfile: Path | None = None,
        update: bool = False,
        dev: bool = False,
        pinned: bool = False,
    ) -> NativeGraph:
        args = (str(consumer),) if isinstance(consumer, Path) else _require_args(consumer)
        arguments = (
            "graph",
            "info",
            "--conf:host",
            "*:tools.build:download_source=False",
            *args,
            *development_args(dev),
            "--lockfile",
            str(lockfile) if lockfile is not None else "",
            *(("--update",) if update else ()),
            *self.source_args,
        )
        graph = command_graph(
            self.run(*arguments, workspace=False) if pinned else self.run(*arguments)
        )
        if not update and lockfile is None and self.remote and self._floating_requirements(graph):
            # A pinned recipe can still depend on packages without a pinned revision.
            return self.graph(consumer, update=True, dev=dev, pinned=pinned)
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
    ) -> NativeGraph:
        return command_graph(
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

    def materialize(
        self,
        graph: NativeGraph,
        archives: Mapping[str, NativeNode],
        sources: tuple[NativePackage, ...],
    ) -> dict[str, Path]:
        """Obtain only selected binaries and checkouts from the original Conan graph."""
        with conan_output():
            api = self.api(configure=True)
            remotes = api.remotes.list(self.remote) if self.remote else []
            paths = {ref: _archive(api, node, remotes) for ref, node in archives.items()}
            if sources:
                _install_sources(api, graph, sources, remotes)
            return paths

    def upload(self, reference: str) -> None:
        self.run("upload", reference, "--remote", self.require_remote(), "--confirm")


def _archive(api: NativeAPI, node: NativeNode, remotes: list[_Remote]) -> Path:
    pref = node.pref
    if missing_binary(node) or not pref.revision:
        raise InvalidPackage(f"Missing Conan binary for {pref.repr_notime()}")
    try:
        if remotes:
            api.download.package(pref, remotes[0])
        return Path(api.cache.package_path(pref))
    except (ConanException, OSError) as exc:
        raise CatalogError(
            f"Could not retrieve package contents for {pref.repr_notime()}: {error_detail(exc)}"
        ) from exc


def _install_sources(
    api: NativeAPI, graph: NativeGraph, sources: tuple[NativePackage, ...], remotes: list[_Remote]
) -> None:
    # graph info starts with download_source=False on every node.
    for package in sources:
        package.conf.define("tools.build:download_source", True)
    try:
        api.install.install_sources(graph, remotes)
    except (ConanException, OSError) as exc:
        raise CatalogError(f"Could not retrieve package sources: {error_detail(exc)}") from exc
    finally:
        for package in sources:
            package.conf.define("tools.build:download_source", False)
