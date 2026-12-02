"""Resolve module graphs, source lists, and associated macro artifacts."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import networkx as nx

from ..api.errors import Conflict, InvalidPackage, NotFound
from ..api.query import SearchQuery
from ..api.records import LocalRecord, Record, Ref
from ..api.rtl import SourceList
from .dependency_graph import Graph
from .rtl import (
    ExternalImport,
    Module,
    RtlConfiguration,
    is_packaged_rtl,
    load_modules,
    packaged_rtl_root,
    source_defines,
    source_paths,
)

if TYPE_CHECKING:
    from ..api.catalog import Catalog
    from ..api.recipes import RtlRecipe


def resolve_sources(
    graph: Graph,
    top: str | None,
    *,
    targets: Iterable[str] | None,
    exclude_macros: bool,
) -> SourceList:
    selected = None if targets is None else frozenset(targets)
    return _SourceLists(graph, exclude_macros=exclude_macros).build(top, selected)


def resolve_testbenches(
    catalog: Catalog,
    project: RtlRecipe,
    module: str | None,
    *,
    targets: Iterable[str] | None,
) -> dict[str, SourceList]:
    resolver = _SourceLists(project._resolve(catalog), exclude_macros=False)
    names = resolver.testbenches()
    if module is not None:
        if module not in names:
            raise InvalidPackage(f"Unknown testbench module {module!r} in {project.name}")
        names = (module,)
    if not names:
        raise InvalidPackage(f"No testbench modules declared in {project.name}")
    selected = None if targets is None else frozenset(targets)
    return {name: resolver.build(name, selected) for name in names}


def resolve_macro_artifacts(
    catalog: Catalog, sources: SourceList, artifact_type: str
) -> tuple[Record, ...]:
    return tuple(_macro_artifact(catalog, macro, artifact_type) for macro in sources.macros)


def _macro_artifact(catalog: Catalog, macro: Ref, artifact_type: str) -> Record:
    if catalog.info(macro).component_kind is not None:
        return catalog.get_result(macro, artifact_type)

    return _legacy_macro_artifact(catalog, macro, artifact_type)


def _legacy_macro_artifact(catalog: Catalog, macro: Ref, artifact_type: str) -> Record:
    query = SearchQuery.for_component(macro, type=artifact_type, version=macro.version)
    compatible = []
    for candidate in catalog.search_refs(query, all_revisions=True):
        if candidate == macro:
            continue
        graph = Graph(catalog, candidate)
        if any(record.ref == macro for record in graph.records):
            compatible.append(graph)
    if not compatible:
        raise NotFound(f"No {artifact_type!r} artifact for RTL macro {macro}")
    if len(compatible) > 1:
        raise Conflict(f"Multiple {artifact_type!r} artifacts for RTL macro {macro}")
    return compatible[0].artifact()


@dataclass
class _Component:
    root: Path
    configuration: RtlConfiguration | None
    modules: dict[str, tuple[Path, Module]]

    def select(
        self, top: str | None, targets: frozenset[str] | None, *, local: bool = False
    ) -> tuple[str | None, frozenset[str]]:
        if self.configuration is None:
            return top, targets or frozenset()
        return self.configuration.select(top, targets, local=local)


@dataclass(frozen=True)
class _SelectedModule:
    root: Path
    manifest: Path
    module: Module
    targets: frozenset[str]


class _SourceLists:
    def __init__(self, graph: Graph, *, exclude_macros: bool) -> None:
        self.graph = graph
        self.exclude_macros = exclude_macros
        self.macros: dict[Ref, None] = {}
        self.components: dict[Ref, _Component] = {}
        self.module_graph: nx.DiGraph[tuple[Ref, str]] = nx.DiGraph()
        self.selected: dict[tuple[Ref, str], _SelectedModule] = {}

    def testbenches(self) -> tuple[str, ...]:
        modules = self._component(self.graph.record.ref).modules
        return tuple(sorted(name for name, (_, module) in modules.items() if module.testbench))

    def build(self, top: str | None, targets: frozenset[str] | None) -> SourceList:
        self.module_graph.clear()
        self.selected.clear()
        self.macros.clear()
        root = self.graph.record
        ref = root.ref
        name, selected = self._component(ref).select(
            top, targets, local=isinstance(root, LocalRecord)
        )
        if name is None:
            raise InvalidPackage(f"Select an RTL top module for {ref}")
        self._visit(ref, name, selected)
        modules = self._ordered_modules((ref, name))
        return SourceList(
            pkg_src=_paths(modules, "pkg_src"),
            rtl_src=_paths(modules, "rtl_src"),
            model_src=_paths(modules, "model_src"),
            incdirs=_paths(modules, "incdirs"),
            macros=tuple(self.macros),
            defines=tuple(
                dict.fromkeys(
                    value
                    for item in modules
                    for value in source_defines(item.module, item.manifest, item.targets)
                )
            ),
        )

    def _ordered_modules(self, root: tuple[Ref, str]) -> tuple[_SelectedModule, ...]:
        try:
            cycle = nx.find_cycle(self.module_graph, source=root)
        except nx.NetworkXNoCycle:
            order = nx.dfs_postorder_nodes(self.module_graph, source=root)
            return tuple(self.selected[key] for key in order)

        nodes = (cycle[0][0], *(target for _, target in cycle))
        chain = " -> ".join(f"{module} ({package})" for package, module in nodes)
        raise InvalidPackage(f"RTL module dependency cycle: {chain}")

    def _component(self, ref: Ref) -> _Component:
        if ref not in self.components:
            record = self.graph.info(ref)
            config = RtlConfiguration.from_payload(record.payload)
            root = self._source_root(ref, record).resolve()
            self.components[ref] = _Component(root, config, load_modules(root))
        return self.components[ref]

    def _source_root(self, ref: Ref, record: LocalRecord | Record) -> Path:
        if is_packaged_rtl(record):
            installed = record if isinstance(record, LocalRecord) else self.graph.get((ref,))[0]
            return packaged_rtl_root(installed)
        with_sources = (
            record if isinstance(record, LocalRecord) else self.graph.get_with_sources((ref,))[0]
        )
        if with_sources.source is None:
            raise InvalidPackage(f"RTL component has no source checkout: {ref}")
        return with_sources.source

    def _visit(self, ref: Ref, name: str, targets: frozenset[str]) -> None:
        key = (ref, name)
        previous = self.selected.get(key)
        if previous is not None:
            if previous.targets != targets:
                raise InvalidPackage(
                    f"RTL module {name!r} in {ref} was requested with different targets: "
                    f"{sorted(previous.targets)} and {sorted(targets)}"
                )
            return
        self.module_graph.add_node(key)
        component = self._component(ref)
        manifest, module = self._module(ref, name)
        self.selected[key] = _SelectedModule(component.root, manifest, module, targets)
        for dependency in module.deps.local:
            self.module_graph.add_edge(key, (ref, dependency))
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
        requested = None if dependency.targets is None else frozenset(dependency.targets)
        config = RtlConfiguration.from_payload(self.graph.info(ref).payload)
        if config is not None and config.is_macro:
            self.macros[ref] = None
            if self.exclude_macros:
                self._validate_macro_import(config, dependency, requested)
                return
        component = self._component(ref)
        for name in dependency.imports:
            if not self._module(ref, name)[1].exported:
                raise InvalidPackage(f"RTL module {name!r} in {ref} is not exported")
            _, targets = component.select(name, requested)
            self.module_graph.add_edge(parent, (ref, name))
            self._visit(ref, name, targets)

    @staticmethod
    def _validate_macro_import(
        config: RtlConfiguration, dependency: ExternalImport, targets: frozenset[str] | None
    ) -> None:
        for name in dependency.imports:
            config.select(name, targets)

    def _dependency(self, parent: Ref, name: str) -> Ref:
        matches = [
            record.ref
            for record in self.graph.dependencies(parent)
            if _matches_component(record, name)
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


def _matches_component(record: Record, name: str) -> bool:
    ref = record.ref
    return name in (ref.component, f"{ref.namespace}.{ref.component}") and (
        ref.team in (None, "rtl") or is_packaged_rtl(record)
    )
