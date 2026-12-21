"""Direct and transitive package queries over one resolved input group."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from functools import cache, partial
from typing import TYPE_CHECKING, TypeVar, cast, overload

from ..errors import InvalidPackage
from ..package import Package
from ..records import Ref

if TYPE_CHECKING:
    from ..._internal.conan.types import InputScope
    from ..catalog import Graph

T = TypeVar("T", bound=Package)


class Dependencies(Mapping[str, Package]):
    """Direct inputs by name or published format. Fetch files only on demand."""

    def __init__(self, graph: Graph, *, scope: InputScope) -> None:
        self._graph = graph
        self._packages: dict[tuple[Ref, type[Package]], Package] = {}
        self._scope = scope
        self._direct = {item.ref.package_name: item.ref for item in graph.dependencies(scope=scope)}

    def __iter__(self) -> Iterator[str]:
        return iter(self._direct)

    def __len__(self) -> int:
        return len(self._direct)

    def __contains__(self, name: object) -> bool:
        return name in self._direct

    def _load(
        self, refs: Iterable[Ref], reader_for: Callable[[Ref], type[Package]], *, lazy: bool = True
    ) -> tuple[Package, ...]:
        """Validate all views first. A group shares one fetch on first file access."""
        selected = tuple((ref, reader_for(ref)) for ref in refs)
        # A lazy all() must never widen an earlier one() request. Eager queries
        # can regroup pending readers because they fetch the selection immediately.
        regroup = not lazy or len(selected) == 1
        missing = {}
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
        return packages

    def _schedule(self, missing: Mapping[tuple[Ref, type[Package]], Package]) -> None:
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

    def _matches(self, result: type[Package], name: str | None = None) -> list[Ref]:
        required = result._ids()
        return [
            ref
            for key, ref in self._direct.items()
            if (name is None or name == key) and required.issubset(self._graph.info(ref).interfaces)
        ]

    def __getitem__(self, name: str) -> Package:
        return self._load((self._direct[name],), self._graph.reader)[0]

    def one(self, result: type[T], *, name: str | None = None) -> T:
        """Require one direct input. Ambiguity never selects an arbitrary package."""
        matches = self._matches(result, name)
        if len(matches) != 1:
            requested = f" named {name!r}" if name else ""
            raise InvalidPackage(
                f"{self._graph.root_ref} requires exactly one {result.__name__}{requested}. "
                f"Matches: {', '.join(map(str, matches)) or 'none'}. "
                f"Direct {self._scope} inputs: {', '.join(self._direct) or 'none'}"
            )
        return cast(T, self._load(matches, lambda _: result)[0])

    def all(self, result: type[T]) -> tuple[T, ...]:
        """Read every direct input of this format through the requested class."""
        return cast(tuple[T, ...], self._load(self._matches(result), lambda _: result))

    def _select(
        self,
        refs: Iterable[Ref],
        interface: type[Package] | None,
        metadata_only: bool,
        keep: Callable[[Ref], bool],
    ) -> tuple[Package, ...]:
        ids = interface._ids() if interface else frozenset()
        selected = [
            ref for ref in refs if ids.issubset(self._graph.info(ref).interfaces) and keep(ref)
        ]

        def reader(ref: Ref) -> type[Package]:
            return interface or self._graph.reader(ref)

        if metadata_only:
            return tuple(reader(ref)(self._graph.info(ref)) for ref in selected)
        return self._load(selected, reader, lazy=False)

    @overload
    def direct(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        interface: type[T],
    ) -> tuple[T, ...]: ...
    @overload
    def direct(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        interface: None = None,
    ) -> tuple[Package, ...]: ...
    def direct(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        interface: type[Package] | None = None,
    ) -> tuple[Package, ...]:
        """Select direct inputs by metadata before fetching files."""

        def keep(ref: Ref) -> bool:
            return select is None or select(self._graph.reader(ref)(self._graph.info(ref)))

        return self._select(self._direct.values(), interface, metadata_only, keep)

    def subgraph(self, package: Package) -> Dependencies:
        """Use a direct input's runtime dependencies, sharing the graph and file cache."""
        ref = package.ref
        if self._direct.get(ref.package_name) != ref:
            raise InvalidPackage(
                f"{ref} is not a direct {self._scope} input of {self._graph.root_ref}"
            )
        return Dependencies(self._graph.for_package(package), scope="runtime")

    @overload
    def topological(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        stop_at: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        interface: type[T],
    ) -> tuple[T, ...]: ...
    @overload
    def topological(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        stop_at: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        interface: None = None,
    ) -> tuple[Package, ...]: ...
    def topological(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        stop_at: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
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
            refs, interface, metadata_only, lambda ref: select is None or select(describe(ref))
        )
