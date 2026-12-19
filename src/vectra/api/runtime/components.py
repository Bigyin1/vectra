"""Component dependencies and their results within one tool invocation."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypeVar, cast, overload

from ..errors import InvalidPackage
from ..package import Package
from ..records import Record
from .definition import InputPackage, Stage

if TYPE_CHECKING:
    from ..recipes import ComponentRecipe
    from ..records import Ref
    from .context import RecipeContext


ResultT = TypeVar("ResultT", bound=InputPackage)
PackageT = TypeVar("PackageT")


@dataclass(frozen=True)
class Component:
    """One dependency of the primary, including results from its selected history."""

    ref: Ref
    _context: RecipeContext = field(repr=False)
    _recipe: ComponentRecipe = field(repr=False)
    _requested: Mapping[str, Stage] = field(repr=False)
    _results: dict[str, InputPackage] = field(default_factory=dict, init=False, repr=False)

    @property
    def primary(self) -> Record:
        """Fetch the primary artifacts without requesting a source checkout."""
        return self._context.graph.artifact(self.ref)

    @overload
    def result(self, stage: Stage[ResultT]) -> ResultT: ...

    @overload
    def result(self, stage: str) -> InputPackage: ...

    def result(self, stage: Stage | str) -> InputPackage:
        """Read a declared result, or supply a typed descriptor for a predecessor."""
        name = stage if isinstance(stage, str) else stage.name
        primary = self._recipe.definition
        producer = primary if primary.name == name else self._requested.get(name, stage)
        if isinstance(producer, str):
            raise InvalidPackage(
                f"Unknown stage {name!r} for {self.ref}. Pass a Stage object for a predecessor"
            )
        if name not in self._results:
            self._results[name] = self._load(producer)
        package = self._results[name]
        if isinstance(stage, Stage):
            stage._check_reader(package)
        return package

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

    def _match(self, kind: type) -> Stage | None:
        """An explicit downstream request takes precedence over the primary."""
        matches = [s for s in self._requested.values() if issubclass(s.result, kind)]
        if len(matches) > 1:
            raise InvalidPackage(
                f"Ambiguous {kind.__name__} for {self.ref}: {[s.name for s in matches]}. "
                f"Use context.components[{self.ref.package_name!r}].result(stage)"
            )
        if matches:
            return matches[0]
        primary = self._recipe.definition
        return primary if issubclass(primary.result, kind) else None


class Components(Mapping[str, Component]):
    """Look up one component by Conan name or collect matching packages across components."""

    def __init__(self, context: RecipeContext, items: Mapping[str, Component]) -> None:
        self._context = context
        self._items = items

    def __getitem__(self, name: str) -> Component:
        return self._items[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def all(self, package_type: type[PackageT], *others: type[PackageT]) -> tuple[PackageT, ...]:
        """Collect in graph order, batching source checkouts and deduplicating concrete results."""
        matches = list(self._matches((package_type, *others)))
        sources = tuple(
            item.ref
            for item, stage, _ in matches
            if stage._with_sources and stage is item._recipe.definition
        )
        if sources:
            self._context.graph.get(sources, with_sources=True)
        packages = {}
        for item, producer, contract in matches:
            package = item.result(producer)
            if isinstance(package, Package):
                package._check_contract(contract)
            packages[item.ref, producer.name] = cast(PackageT, package)
        return tuple(packages.values())

    def _matches(self, contracts: tuple[type, ...]) -> Iterator[tuple[Component, Stage, type]]:
        for item in self.values():
            for kind in contracts:
                if stage := item._match(kind):
                    yield item, stage, kind
