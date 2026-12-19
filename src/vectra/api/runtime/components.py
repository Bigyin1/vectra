"""Component dependencies and their results within one tool invocation."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypeVar, overload

from ..errors import InvalidPackage
from ..records import Record
from .definition import InputPackage, Stage

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
    from ..recipes import ComponentRecipe
    from ..records import Ref
    from .context import RecipeContext


ResultT = TypeVar("ResultT", bound=InputPackage)


@dataclass(frozen=True)
class Component:
    """One dependency of the primary, including results from its selected history."""

    ref: Ref
    _context: RecipeContext = field(repr=False)
    _recipe: ComponentRecipe = field(repr=False)
    _requested: Mapping[str, Stage] = field(repr=False)
    _results: dict[str, InputPackage] = field(default_factory=dict, init=False, repr=False)

    @property
    def primary_stage(self) -> Stage:
        return self._recipe.definition

    @property
    def final_stage(self) -> Stage:
        return self._recipe.final_stage or self.primary_stage

    @property
    def dependencies(self) -> tuple[Component, ...]:
        """Direct component edges without fetching any artifacts."""
        return self._context.components._children(self.ref)

    @property
    def primary(self) -> Record:
        """Fetch the primary artifacts without requesting a source checkout."""
        return self._context.graph.artifact(self.ref)

    @overload
    def result(self, stage: Stage[ResultT]) -> ResultT: ...

    @overload
    def result(self, stage: str | None = None) -> InputPackage: ...

    def result(self, stage: Stage | str | None = None) -> InputPackage:
        """Read the final result or a specific stage from the same history."""
        stage = self.final_stage if stage is None else stage
        name = stage if isinstance(stage, str) else stage.name
        producer = self._producer(name, stage)
        if isinstance(stage, Stage):
            stage._check_result_type(producer.result)
        if name not in self._results:
            self._results[name] = self._load(producer)
        package = self._results[name]
        producer._check_result_type(type(package))
        return package

    def _producer(self, name: str, stage: Stage | str) -> Stage:
        if name == self.primary_stage.name:
            return self.primary_stage
        if name == self.final_stage.name:
            return self.final_stage
        producer = self._requested.get(name, stage)
        if isinstance(producer, str):
            raise InvalidPackage(
                f"Unknown stage {name!r} for {self.ref}. Pass a Stage object for a predecessor"
            )
        return producer

    def _load(self, stage: Stage) -> InputPackage:
        if stage is self._recipe.definition:
            primary: InputPackage = stage._load(self._context.graph, self.ref)
            return primary
        name = self.ref.package_name
        pins = self._context._pins(name)
        record = pins.result(self._context.catalog, stage.name, with_sources=stage._with_sources)
        package = stage._wrap(record)
        self._context._selected_stages[name] = pins
        return package


class Components(Mapping[str, Component]):
    """The primary dependency graph, keyed by Conan name and ordered leaves first."""

    def __init__(self, context: RecipeContext, items: Mapping[str, Component]) -> None:
        self._context = context
        self._items = items

    def __getitem__(self, name: str) -> Component:
        return self._items[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def _children(self, parent: Ref) -> tuple[Component, ...]:
        return tuple(
            self[record.ref.package_name]
            for record in self._context.graph.dependencies(parent)
            if record.ref.package_name in self
        )

    @property
    def direct(self) -> tuple[Component, ...]:
        return self._children(self._context.graph.root_ref)

    def topological(
        self, *, stop_at: Callable[[Component], bool] | None = None
    ) -> tuple[Component, ...]:
        """Include a boundary component and skip its outgoing dependency edges."""
        if stop_at is None:
            return tuple(self.values())
        records = self._context.graph.walk(
            (item.ref for item in self.direct),
            include=lambda record: record.ref.package_name in self,
            stop_at=lambda record: stop_at(self[record.ref.package_name]),
        )
        return tuple(self[record.ref.package_name] for record in records)


class PrivatePackages(Mapping[str, Record]):
    """Direct resources of a working stage, with an explicit transitive traversal."""

    def __init__(self, graph: Graph, roots: tuple[Ref, ...]) -> None:
        self._graph = graph
        self._roots = {ref.package_name: ref for ref in roots}

    def __getitem__(self, name: str) -> Record:
        return self._graph.artifact(self._roots[name])

    def __iter__(self) -> Iterator[str]:
        return iter(self._roots)

    def __len__(self) -> int:
        return len(self._roots)

    @property
    def direct(self) -> tuple[Record, ...]:
        return tuple(self.values())

    def topological(self) -> tuple[Record, ...]:
        """Fetch all resources reachable from this stage's own requirements."""
        records = self._graph.walk(self._roots.values())
        return self._graph.get(tuple(item.ref for item in records))
