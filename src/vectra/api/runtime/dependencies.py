"""Direct and transitive package queries over one resolved input group."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from functools import cache
from typing import TYPE_CHECKING, TypeVar, cast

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
        self, refs: Iterable[Ref], reader_for: Callable[[Ref], type[Package]]
    ) -> tuple[Package, ...]:
        """Cache each view separately. The graph shares files across all readers."""
        selected = tuple((ref, reader_for(ref)) for ref in refs)
        missing = {ref: reader for ref, reader in selected if (ref, reader) not in self._packages}
        sources: set[Ref] = set()
        for ref, reader in missing.items():
            info = self._graph.info(ref)
            reader._check_input(info)
            if reader._source_policy != "none" and info.has_source:
                sources.add(ref)
        if sources or len(missing) > 1:
            self._graph._fetch(missing, sources)
        for ref, reader in missing.items():
            self._packages[ref, reader] = reader(self._graph.artifact(ref))
        return tuple(self._packages[key] for key in selected)

    def _matches(self, result: type[Package], name: str | None = None) -> list[Ref]:
        # Select by format first. A matching input with a wrong major must fail
        # validation before download, even for an optional all() query.
        schema_id = None if result is Package else result._schema()[0]
        return [
            ref
            for key, ref in self._direct.items()
            if (name is None or key == name) and self._graph.info(ref).schema_id == schema_id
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

    def direct(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        readers: tuple[type[Package], ...] = (),
    ) -> tuple[Package, ...]:
        """Return just this group's immediate inputs in iteration order.

        Selection sees metadata before any files are requested. Reader defaults
        apply only to this query, as in topological().
        """
        graph = self._graph.with_readers(readers)
        refs = self._direct.values()
        if select is None and not metadata_only:
            return self._load(refs, graph.reader)

        metadata = (graph.reader(ref)(graph.info(ref)) for ref in refs)
        selected = tuple(item for item in metadata if select is None or select(item))
        if metadata_only:
            return selected
        return self._load((item.ref for item in selected), graph.reader)

    def subgraph(self, package: Package) -> Dependencies:
        """Use a direct input's runtime dependencies, sharing the graph and file cache."""
        ref = package.ref
        if self._direct.get(ref.package_name) != ref:
            raise InvalidPackage(
                f"{ref} is not a direct {self._scope} input of {self._graph.root_ref}"
            )
        return Dependencies(self._graph.for_package(package), scope="runtime")

    def topological(
        self,
        *,
        select: Callable[[Package], bool] | None = None,
        stop_at: Callable[[Package], bool] | None = None,
        metadata_only: bool = False,
        readers: tuple[type[Package], ...] = (),
    ) -> tuple[Package, ...]:
        """Visit dependencies first. Predicates always see typed metadata without files.

        select controls the result, stop_at cuts outgoing edges independently.
        A dependency reachable on another path is still visited once.
        readers supplies default views for this query without filtering the result.
        """
        graph = self._graph.with_readers(readers)

        @cache
        def describe(ref: Ref) -> Package:
            return graph.reader(ref)(graph.info(ref))

        records = graph.walk(
            self._direct.values(),
            select=(lambda item: select(describe(item.ref))) if select is not None else None,
            stop_at=(lambda item: stop_at(describe(item.ref))) if stop_at is not None else None,
        )
        if metadata_only:
            return tuple(describe(item.ref) for item in records)
        return self._load((item.ref for item in records), graph.reader)
