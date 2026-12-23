"""Direct and transitive package queries over one resolved input group."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import cache, partial
from typing import TYPE_CHECKING, TypeVar, cast, overload

from ..errors import InvalidPackage
from ..package import Package
from ..records import Ref

if TYPE_CHECKING:
    from ..._internal.conan.types import InputScope
    from ..catalog import Graph

T = TypeVar("T", bound=Package)


@dataclass(frozen=True)
class DependencyGraph:
    """Selected packages and direct edges within a single traversal."""

    _roots: tuple[Package, ...]
    _nodes: Mapping[Ref, Package]
    _edges: Mapping[Ref, tuple[Package, ...]]

    def topological(self) -> tuple[Package, ...]:
        """Return each selected package once, producers first."""
        return tuple(self._nodes.values())

    def dependencies(self, package: Package | None = None) -> tuple[Package, ...]:
        """Return selected roots or one node's children, respecting cut points."""
        if package is None:
            return self._roots
        if self._nodes.get(package.ref) is not package:
            raise InvalidPackage(f"{package.ref} is not a node of this traversal")
        return self._edges[package.ref]


class Dependencies(Mapping[str, Package]):
    """Direct inputs by name, local purpose or format. Fetch files only on demand."""

    def __init__(self, graph: Graph, *, scope: InputScope, group: str | None = None) -> None:
        self._graph = graph
        self._packages: dict[tuple[Ref, type[Package]], Package] = {}
        self._scope = scope
        self._groups: dict[str, Dependencies] = {}
        self._group = group
        self._direct = {
            item.ref.package_name: item.ref
            for item in graph.dependencies(scope=scope)
            if group is None or graph._input_group(item.ref.package_name) == group
        }

    def group(self, name: str) -> Dependencies:
        """Restrict the direct roots by their purpose in the working recipe."""
        if not isinstance(name, str) or not name.strip():
            raise InvalidPackage("Expected a non-empty input group")
        if self._group is not None and self._group != name:
            raise InvalidPackage(f"Already restricted to input group {self._group!r}")
        if self._group == name:
            return self
        if name not in self._groups:
            self._groups[name] = Dependencies(self._graph, scope=self._scope, group=name)
        return self._groups[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._direct)

    def __len__(self) -> int:
        return len(self._direct)

    def __contains__(self, name: object) -> bool:
        return name in self._direct

    def _load(
        self, refs: Iterable[Ref], reader_for: Callable[[Ref], type[T]], *, lazy: bool = True
    ) -> tuple[T, ...]:
        """Validate all views first. A group shares one fetch on first file access."""
        selected = tuple((ref, reader_for(ref)) for ref in refs)
        # A lazy all() must never widen an earlier one() request. Eager queries
        # can regroup pending readers because they fetch the selection immediately.
        regroup = not lazy or len(selected) == 1
        missing: dict[tuple[Ref, type[Package]], Package] = {}
        for key in selected:
            ref, reader = key
            existing = self._packages.get(key)
            if existing is None:
                missing[key] = reader(self._graph.info(ref))
            elif regroup and existing._access.load is not None:
                missing[key] = existing
        self._schedule(missing)
        self._packages.update(missing)
        packages = tuple(self._packages[key] for key in selected)
        if not lazy:
            for package in packages:
                package._contents()
        # The cache key includes the exact reader used to construct each value.
        return cast(tuple[T, ...], packages)

    def _schedule(self, missing: Mapping[tuple[Ref, type[Package]], Package]) -> None:
        if self._graph._build_only or not missing:
            return
        sources = {
            ref
            for (ref, reader), package in missing.items()
            if reader._source_policy != "none" and package.has_source
        }
        load = self._graph._store.loader(tuple(ref for ref, _ in missing), sources)
        for (ref, _), package in missing.items():
            package._access.load = partial(load, ref)
            if ref not in sources and package.has_source:
                package._access.load_source = partial(self._graph._store.loader((ref,), {ref}), ref)

    def _matches(
        self, result: type[Package], *, declared_only: bool, name: str | None = None
    ) -> list[Ref]:
        if not isinstance(declared_only, bool):
            raise InvalidPackage("declared_only must be a boolean")
        required = result._ids()
        matches = []
        for key, ref in self._direct.items():
            if name is not None and name != key:
                continue
            if declared_only and not self._graph._declares(key, required):
                continue
            if required.issubset(self._graph.info(ref).interfaces):
                matches.append(ref)
        return matches

    def __getitem__(self, name: str) -> Package:
        return self._load((self._direct[name],), self._graph.reader)[0]

    def one(self, result: type[T], *, name: str | None = None, declared_only: bool = False) -> T:
        """Require one direct match, optionally limited to explicitly requested interfaces."""
        matches = self._matches(result, name=name, declared_only=declared_only)
        if len(matches) != 1:
            requested = f" named {name!r}" if name else ""
            kind = "declared " if declared_only else ""
            raise InvalidPackage(
                f"{self._graph.root_ref} requires exactly one {kind}{result.__name__}{requested}. "
                f"Matches: {', '.join(map(str, matches)) or 'none'}. "
                f"Direct {self._scope} inputs: {', '.join(self._direct) or 'none'}"
            )
        return self._load(matches, lambda _: result)[0]

    def all(self, result: type[T], *, declared_only: bool = False) -> tuple[T, ...]:
        """Read direct matches in order, optionally requiring the recipe to request them."""
        matches = self._matches(result, declared_only=declared_only)
        return self._load(matches, lambda _: result)

    def _select(
        self,
        refs: Iterable[Ref],
        interface: type[Package] | None,
        *,
        metadata_only: bool,
        prefetch: bool,
        keep: Callable[[Ref], bool],
    ) -> tuple[Package, ...]:
        selected = [
            ref
            for ref in refs
            if (interface is None or interface._matches(self._graph.info(ref))) and keep(ref)
        ]

        def reader(ref: Ref) -> type[Package]:
            return interface or self._graph.reader(ref)

        if self._graph._build_only and prefetch:
            raise InvalidPackage("Published build inputs are metadata-only")
        if metadata_only:
            if prefetch:
                raise InvalidPackage("Choose either metadata_only or prefetch")
            return tuple(reader(ref)(self._graph.info(ref)) for ref in selected)
        return self._load(selected, reader, lazy=not prefetch)

    @overload
    def direct(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        prefetch: bool = False,
        interface: type[T],
    ) -> tuple[T, ...]: ...
    @overload
    def direct(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        prefetch: bool = False,
        interface: None = None,
    ) -> tuple[Package, ...]: ...
    def direct(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        prefetch: bool = False,
        interface: type[Package] | None = None,
    ) -> tuple[Package, ...]:
        """Select direct inputs by metadata before fetching files."""

        def keep(ref: Ref) -> bool:
            return select is None or select(self._graph.reader(ref)(self._graph.info(ref)))

        return self._select(
            self._direct.values(),
            interface,
            metadata_only=metadata_only,
            prefetch=prefetch,
            keep=keep,
        )

    def subgraph(self, package: Package) -> Dependencies:
        """Follow a direct input's runtime edges, or build edges in a build query."""
        ref = package.ref
        if self._direct.get(ref.package_name) != ref:
            raise InvalidPackage(
                f"{ref} is not a direct {self._scope} input of {self._graph.root_ref}"
            )
        if self._graph._build_only:
            return Dependencies(self._graph._build_view(package), scope="build")
        return Dependencies(self._graph.for_package(package), scope="runtime")

    @overload
    def topological(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        stop_at: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        prefetch: bool = False,
        interface: type[T],
    ) -> tuple[T, ...]: ...
    @overload
    def topological(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        stop_at: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        prefetch: bool = False,
        interface: None = None,
    ) -> tuple[Package, ...]: ...
    def topological(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        stop_at: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        prefetch: bool = False,
        interface: type[Package] | None = None,
    ) -> tuple[Package, ...]:
        """Select dependencies first, pruning only at stop_at by metadata before fetching files."""

        @cache
        def describe(ref: Ref) -> Package:
            return self._graph.reader(ref)(self._graph.info(ref))

        refs = (
            record.ref
            for record in self._graph.walk(
                self._direct.values(),
                stop_at=(lambda item: stop_at(describe(item.ref))) if stop_at else None,
            )
        )
        return self._select(
            refs,
            interface,
            metadata_only=metadata_only,
            prefetch=prefetch,
            keep=lambda ref: select is None or select(describe(ref)),
        )

    def graph(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        stop_at: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
    ) -> DependencyGraph:
        """Inspect the induced graph without fetching archives or checkouts."""
        stopped: set[Ref] = set()

        def cut(package: Package) -> bool:
            if stop_at is None or not stop_at(package):
                return False
            stopped.add(package.ref)
            return True

        packages = self.topological(
            select=select, stop_at=cut if stop_at else None, metadata_only=metadata_only
        )
        nodes = {item.ref: item for item in packages}
        scope: InputScope = "build" if self._graph._build_only else "runtime"
        edges = {
            ref: ()
            if ref in stopped
            else tuple(
                nodes[item.ref]
                for item in self._graph.dependencies(ref, scope=scope)
                if item.ref in nodes
            )
            for ref in nodes
        }
        roots = tuple(nodes[ref] for ref in self._direct.values() if ref in nodes)
        return DependencyGraph(roots, nodes, edges)
