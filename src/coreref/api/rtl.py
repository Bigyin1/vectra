"""Build ordered RTL source lists from local declarations and resolved components."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import networkx as nx

from .._internal.rtl import (
    ExternalImport,
    Module,
    RtlConfiguration,
    load_modules,
    source_defines,
    source_paths,
)
from .errors import InvalidPackage
from .graph import Graph
from .records import LocalRecord, Ref


@dataclass(frozen=True)
class SourceList:
    """Absolute paths in dependency order, with stable deduplication within each group."""

    pkg_src: tuple[Path, ...]
    rtl_src: tuple[Path, ...]
    model_src: tuple[Path, ...]
    incdirs: tuple[Path, ...]
    defines: tuple[str, ...]

    @property
    def files(self) -> tuple[Path, ...]:
        """All files in compilation order, starting with HDL packages."""
        return tuple(dict.fromkeys((*self.pkg_src, *self.rtl_src, *self.model_src)))


def source_list(
    graph: Graph, top: str | None = None, *, targets: Iterable[str] | None = None
) -> SourceList:
    """Generate a source list for the root of a resolved local or published graph.

    Read module files from the sources and use the graph's direct component dependencies
    to resolve external imports. Omitted targets use the root package defaults. A hard
    macro's published top and targets are fixed for both root and external use.
    """
    return _SourceLists(graph).build(top, None if targets is None else frozenset(targets))


@dataclass
class _Component:
    root: Path
    configuration: RtlConfiguration | None
    modules: dict[str, tuple[Path, Module]]

    def select(
        self, top: str | None, targets: frozenset[str] | None
    ) -> tuple[str | None, frozenset[str]]:
        if self.configuration is None:
            return top, targets or frozenset()
        return self.configuration.select(top, targets)


@dataclass(frozen=True)
class _SelectedModule:
    root: Path
    manifest: Path
    module: Module
    targets: frozenset[str]


class _SourceLists:
    def __init__(self, graph: Graph) -> None:
        self.graph = graph
        self.components: dict[Ref, _Component] = {}
        self.network: nx.DiGraph[tuple[Ref, str]] = nx.DiGraph()
        self.selected: dict[tuple[Ref, str], _SelectedModule] = {}

    def build(self, top: str | None, targets: frozenset[str] | None) -> SourceList:
        ref = self.graph.record.ref
        name, selected = self._component(ref).select(top, targets)
        if name is None:
            raise InvalidPackage(f"Select an RTL top module for {ref}")
        self._visit(ref, name, selected)
        if not nx.is_directed_acyclic_graph(self.network):
            cycle = nx.find_cycle(self.network)
            chain = " -> ".join(
                f"{module} ({package})"
                for package, module in [cycle[0][0], *(target for _, target in cycle)]
            )
            raise InvalidPackage(f"RTL module dependency cycle: {chain}")
        order = nx.dfs_postorder_nodes(self.network, source=(ref, name))
        modules = tuple(self.selected[key] for key in order)
        return SourceList(
            pkg_src=_paths(modules, "pkg_src"),
            rtl_src=_paths(modules, "rtl_src"),
            model_src=_paths(modules, "model_src"),
            incdirs=_paths(modules, "incdirs"),
            defines=tuple(
                dict.fromkeys(
                    value
                    for item in modules
                    for value in source_defines(item.module, item.manifest, item.targets)
                )
            ),
        )

    def _component(self, ref: Ref) -> _Component:
        if ref not in self.components:
            record = self.graph.info(ref)
            config = RtlConfiguration.from_payload(record.payload)
            installed = (
                record
                if isinstance(record, LocalRecord)
                else self.graph.get_with_sources((ref,))[0]
            )
            if installed.source is None:
                raise InvalidPackage(f"RTL component has no source checkout: {ref}")
            root = installed.source.resolve()
            self.components[ref] = _Component(root, config, load_modules(root))
        return self.components[ref]

    def _visit(self, ref: Ref, name: str, targets: frozenset[str]) -> None:
        key = (ref, name)
        if key in self.selected:
            if self.selected[key].targets != targets:
                raise InvalidPackage(
                    f"RTL module {name!r} in {ref} was requested with different targets"
                )
            return
        self.network.add_node(key)
        component = self._component(ref)
        manifest, module = self._module(ref, name)
        self.selected[key] = _SelectedModule(component.root, manifest, module, targets)
        for dependency in module.deps.local:
            self.network.add_edge(key, (ref, dependency))
            self._visit(ref, dependency, targets)
        for external in module.deps.external:
            self._import(key, external)

    def _module(self, ref: Ref, name: str) -> tuple[Path, Module]:
        try:
            return self._component(ref).modules[name]
        except KeyError as error:
            raise InvalidPackage(f"Unknown RTL module {name!r} in {ref}") from error

    def _import(self, parent: tuple[Ref, str], dependency: ExternalImport) -> None:
        ref = self._dependency(parent[0], dependency.name)
        component = self._component(ref)
        requested = None if dependency.targets is None else frozenset(dependency.targets)
        for name in dependency.imports:
            if not self._module(ref, name)[1].exported:
                raise InvalidPackage(f"RTL module {name!r} in {ref} is not exported")
            _, targets = component.select(name, requested)
            self.network.add_edge(parent, (ref, name))
            self._visit(ref, name, targets)

    def _dependency(self, parent: Ref, name: str) -> Ref:
        matches = [
            record.ref
            for record in self.graph.dependencies(parent)
            if _matches_component(record.ref, name)
        ]
        if len(matches) != 1:
            raise InvalidPackage(
                f"Expected one direct RTL dependency {name!r} of {parent}, got {matches}"
            )
        return matches[0]


def _paths(modules: tuple[_SelectedModule, ...], group: str) -> tuple[Path, ...]:
    paths: dict[Path, None] = {}
    for item in modules:
        entries = getattr(item.module, group)
        paths.update(
            dict.fromkeys(
                source_paths(
                    entries, item.manifest, item.root, item.targets, directories=group == "incdirs"
                )
            )
        )
    return tuple(paths)


def _matches_component(ref: Ref, name: str) -> bool:
    return ref.view in (None, "rtl") and name in (ref.component, f"{ref.namespace}.{ref.component}")


__all__ = ["SourceList", "source_list"]
