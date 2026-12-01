"""Build ordered RTL source lists from local declarations and resolved components."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

import networkx as nx

from .._internal.dependency_graph import Graph
from .._internal.rtl import (
    ExternalImport,
    Module,
    RtlConfiguration,
    load_modules,
    source_defines,
    source_paths,
)
from .errors import Conflict, InvalidPackage, NotFound
from .query import SearchQuery
from .records import LocalRecord, Record, Ref

if TYPE_CHECKING:
    from .catalog import Catalog
    from .recipes import PackageRecipe, RtlRecipe


@dataclass(frozen=True)
class SourceList:
    """Absolute paths in dependency order, with stable deduplication within each group."""

    pkg_src: tuple[Path, ...]
    rtl_src: tuple[Path, ...]
    model_src: tuple[Path, ...]
    incdirs: tuple[Path, ...]
    defines: tuple[str, ...]
    macros: tuple[Ref, ...] = ()

    @property
    def files(self) -> tuple[Path, ...]:
        """All files in compilation order, starting with HDL packages."""
        return tuple(dict.fromkeys((*self.pkg_src, *self.rtl_src, *self.model_src)))


class RtlKind(str, Enum):
    """Kinds of RTL packages declared in a project manifest."""

    SOFT_IP = "soft-ip"
    HARD_MACRO = "hard-macro"


@dataclass(frozen=True)
class RtlMetadata:
    """RTL package kind, default top module, and ordered default targets.

    A published hard macro fixes the top and targets to match its physical artifacts.
    A local recipe or a soft IP package allows callers to choose them per source list.
    """

    kind: RtlKind
    top: str | None = None
    targets: tuple[str, ...] = ()


class RtlPackage:
    """Typed access to a published or editable RTL source package.

    Construct from a package record returned by the catalog. Metadata and the exact
    reference are available without fetching files or checking out the repository.
    """

    def __init__(self, record: Record) -> None:
        if record.ref.team not in (None, "rtl") or not record.has_source:
            raise InvalidPackage(f"{record.ref} is not an RTL source package")
        self._record = record
        config = RtlConfiguration.from_payload(record.payload)
        self._metadata = (
            RtlMetadata(RtlKind(config.kind), config.top, tuple(config.targets))
            if config is not None
            else None
        )

    @property
    def ref(self) -> Ref:
        """The RTL package coordinates, including the resolved revision."""
        return self._record.ref

    @property
    def metadata(self) -> RtlMetadata | None:
        """The RTL configuration declared in the manifest, if present."""
        return self._metadata

    @property
    def source(self) -> Path | None:
        """Path to the checkout if the supplied record already has one."""
        return self._record.source

    @property
    def files(self) -> Mapping[str, Path]:
        """Local artifact paths when the supplied record includes fetched files."""
        return self._record.files

    def sources(
        self,
        catalog: Catalog,
        module: str | None = None,
        *,
        targets: Iterable[str] | None = None,
        exclude_macros: bool = False,
        lockfile: Path | None = None,
    ) -> SourceList:
        """Resolve the source list of this release using its published dependencies."""
        return source_list(
            catalog,
            self.ref,
            module,
            targets=targets,
            exclude_macros=exclude_macros,
            lockfile=lockfile,
        )


def source_list(  # noqa: PLR0913 - independent source selection options
    catalog: Catalog,
    project: PackageRecipe | Ref,
    top: str | None = None,
    *,
    targets: Iterable[str] | None = None,
    exclude_macros: bool = False,
    lockfile: Path | None = None,
) -> SourceList:
    """Generate the source list of a local recipe or published RTL package.

    Working recipes require their checked-in lockfile. For a published reference,
    pass the consumer lockfile to retain its dependency selection. External imports
    follow declared component dependencies. With ``exclude_macros``, dependency macro
    branches stop at their RTL package, and shared modules reached along other paths
    still contribute their files.
    ``SourceList.macros`` records the exact macro references reached during generation.
    The local root accepts module and target overrides. Imported hard macros and
    hard macros addressed by a package reference use their fixed configuration.
    """
    graph = (
        Graph(catalog, project, lockfile=lockfile)
        if isinstance(project, Ref)
        else project._resolve(catalog)
    )
    selected = None if targets is None else frozenset(targets)
    return _SourceLists(graph, exclude_macros=exclude_macros).build(top, selected)


def testbench_sources(
    catalog: Catalog,
    project: RtlRecipe,
    module: str | None = None,
    *,
    targets: Iterable[str] | None = None,
) -> dict[str, SourceList]:
    """Resolve one or all local modules marked ``testbench: true``.

    Omitting the module selects all testbenches in name order. Each gets an
    independent source list using the same resolved Conan dependencies.
    """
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


def macro_artifacts(
    catalog: Catalog, sources: SourceList, artifact_type: str, *, lockfile: Path | None = None
) -> tuple[Record, ...]:
    """Fetch one artifact package per macro in the source list.

    Match the component, release version, artifact type, and exact RTL reference
    in the candidate's dependencies. Packaged files are downloaded individually.
    References to external files, such as NFS paths, are available in the payload.
    With a consumer lockfile, select only artifacts already captured in it.
    """
    if not sources.macros:
        return ()
    locked = (
        tuple(map(Ref, catalog._client.locked_references(lockfile))) if lockfile is not None else ()
    )
    return tuple(
        _macro_artifact(catalog, macro, artifact_type, locked, lockfile=lockfile)
        for macro in sources.macros
    )


def _macro_artifact(
    catalog: Catalog,
    macro: Ref,
    artifact_type: str,
    locked: tuple[Ref, ...],
    *,
    lockfile: Path | None,
) -> Record:
    query = SearchQuery.for_component(macro, type=artifact_type, version=macro.version)
    candidates = (
        catalog.search_refs(query) if lockfile is None else tuple(filter(query.matches_ref, locked))
    )
    compatible = []
    for candidate in candidates:
        if candidate == macro:
            continue
        graph = Graph(catalog, candidate, lockfile=lockfile)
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
        if config is not None and config.kind == "hard-macro":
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
    return ref.team in (None, "rtl") and name in (ref.component, f"{ref.namespace}.{ref.component}")


__all__ = [
    "RtlKind",
    "RtlMetadata",
    "RtlPackage",
    "SourceList",
    "macro_artifacts",
    "source_list",
    "testbench_sources",
]
