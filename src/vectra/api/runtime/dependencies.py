"""Direct and transitive package queries over one resolved input group."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from typing import TYPE_CHECKING, TypeVar, cast

from ..errors import InvalidPackage
from ..package import Package
from ..records import Ref

if TYPE_CHECKING:
    from ..catalog import Graph

T = TypeVar("T", bound=Package)


class Dependencies(Mapping[str, Package]):
    """Direct inputs by name or exact result class. Fetch files only on demand."""

    def __init__(self, graph: Graph, *, upstream: bool) -> None:
        self._graph = graph
        self._packages: dict[Ref, Package] = {}
        self._group = "upstream" if upstream else "dependencies"
        names = graph._upstream_names
        direct = {item.ref.package_name: item.ref for item in graph.dependencies()}
        self._direct = {key: ref for key, ref in direct.items() if (key in names) == upstream}
        self._complete = len(self._direct) == len(direct)

    def __iter__(self) -> Iterator[str]:
        return iter(self._direct)

    def __len__(self) -> int:
        return len(self._direct)

    def __contains__(self, name: object) -> bool:
        return name in self._direct

    def _reader(self, ref: Ref) -> type[Package]:
        from ..recipes import PackageRecipe

        recipe = self._graph.loaded_recipe(ref)
        return recipe.result if isinstance(recipe, PackageRecipe) else Package

    def _load(self, refs: Iterable[Ref]) -> tuple[Package, ...]:
        """Check the selected contracts before fetching any of their contents."""
        selected = tuple(refs)
        readers = {ref: self._reader(ref) for ref in selected if ref not in self._packages}
        sources = []
        for ref, reader in readers.items():
            info = self._graph.info(ref)
            reader._check_input(info)
            if reader._source_policy != "none" and info.has_source:
                sources.append(ref)
        if sources:
            self._graph.get(tuple(sources), with_sources=True)
        for ref, reader in readers.items():
            self._packages[ref] = reader(self._graph.artifact(ref))
        return tuple(self._packages[ref] for ref in selected)

    def __getitem__(self, name: str) -> Package:
        return self._load((self._direct[name],))[0]

    def one(self, result: type[T], *, name: str | None = None) -> T:
        """Require one direct input. Ambiguity never selects an arbitrary package."""
        matches = [
            ref
            for key, ref in self._direct.items()
            if (name is None or key == name) and self._reader(ref) is result
        ]
        if len(matches) != 1:
            requested = f" named {name!r}" if name else ""
            raise InvalidPackage(
                f"{self._graph.root_ref} requires exactly one {result.__name__}{requested}. "
                f"Matches: {', '.join(map(str, matches)) or 'none'}. "
                f"Direct inputs in ctx.{self._group}: {', '.join(self._direct) or 'none'}"
            )
        return cast(T, self._load(matches)[0])

    def all(self, result: type[T]) -> tuple[T, ...]:
        """Get all direct packages declaring this result type."""
        matches = (ref for ref in self._direct.values() if self._reader(ref) is result)
        return cast(tuple[T, ...], self._load(matches))

    def topological(self) -> tuple[Package, ...]:
        """Read the closure of this group's direct inputs in dependency order."""
        if not self._direct:
            return ()
        if not self._complete:
            return self._load(item.ref for item in self._graph.walk(self._direct.values()))
        return self._load(
            ref for ref in self._graph.topological_refs if ref != self._graph.root_ref
        )
