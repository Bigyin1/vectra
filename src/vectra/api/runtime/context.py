"""Read inputs from one Conan graph shared by the tools in a context."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, TypeVar, cast

from ..errors import InvalidPackage
from ..package import Package
from ..recipes import PackageRecipe
from ..records import Ref

if TYPE_CHECKING:
    from ..catalog import Catalog, Graph

T = TypeVar("T", bound=Package)


class Dependencies(Mapping[str, Package]):
    """Direct inputs by name or exact result class. Fetch files only on demand."""

    def __init__(self, graph: Graph) -> None:
        self._graph = graph
        self._packages: dict[Ref, Package] = {}
        self._direct = {item.ref.package_name: item.ref for item in graph.dependencies()}

    def __iter__(self) -> Iterator[str]:
        return iter(self._direct)

    def __len__(self) -> int:
        return len(self._direct)

    def __contains__(self, name: object) -> bool:
        return name in self._direct

    def _reader(self, ref: Ref) -> type[Package]:
        recipe = self._graph.loaded_recipe(ref)
        if isinstance(recipe, PackageRecipe) and recipe.stage is not None:
            return recipe.stage.result
        return Package

    def _load(self, ref: Ref) -> Package:
        if ref not in self._packages:
            self._packages[ref] = self._read(ref)
        return self._packages[ref]

    def _read(self, ref: Ref) -> Package:
        reader = self._reader(ref)
        info = self._graph.info(ref)
        if reader is not Package:
            reader.check_schema(info)
        if reader._source_policy != "none" and info.has_source:
            record = self._graph.get((ref,), with_sources=True)[0]
        else:
            record = self._graph.artifact(ref)
        return reader(record)

    def __getitem__(self, name: str) -> Package:
        return self._load(self._direct[name])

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
                f"Direct inputs: {', '.join(self._direct) or 'none'}"
            )
        return cast(T, self._load(matches[0]))

    def all(self, result: type[T]) -> tuple[T, ...]:
        """Get all direct packages declaring this result type."""
        return tuple(
            cast(T, self._load(ref)) for ref in self._direct.values() if self._reader(ref) is result
        )

    def topological(self) -> tuple[Package, ...]:
        """Read the transitive inputs in dependency order, each exactly once."""
        return tuple(self._load(item.ref) for item in self._graph.walk(self._direct.values()))

    def is_ancestor(self, ancestor: Ref, descendant: Ref) -> bool:
        """Check strict reachability in this graph, without fetching files."""
        graph = self._graph
        if ancestor == graph.root_ref:
            return False
        target = graph.resolve_ref(ancestor)
        children = graph.dependencies(
            None if descendant == graph.root_ref else graph.resolve_ref(descendant)
        )
        return any(item.ref == target for item in graph.walk(child.ref for child in children))


@dataclass(frozen=True, kw_only=True)
class RecipeContext:
    """A read-only view of the inputs of a published or working package."""

    catalog: Catalog
    ref: Ref

    @cached_property
    def graph(self) -> Graph:
        return self.catalog.resolve(self.ref)

    @cached_property
    def dependencies(self) -> Dependencies:
        return Dependencies(self.graph)
