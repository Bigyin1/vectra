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
        primary: Stage | None = getattr(self._recipe, "primary_stage", None)
        producer = primary if primary and primary.name == name else self._requested.get(name, stage)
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
        if stage is getattr(self._recipe, "primary_stage", None):
            primary: InputPackage = stage._load_primary(self._context.graph, self.ref)
            return primary
        name = self.ref.package_name
        pins = self._context._pins(name)
        package = stage._wrap(pins.result(self._context.catalog, stage.name))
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
        primary: Stage | None = getattr(self._recipe, "primary_stage", None)
        return primary if primary and issubclass(primary.result, kind) else None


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
        matches: dict[tuple[Ref, str], tuple[Component, Stage]] = {}
        sources = []
        for component in self.values():
            for kind in (package_type, *others):
                stage = component._match(kind)
                if stage is None:
                    continue
                matches[component.ref, stage.name] = (component, stage)
                if (
                    issubclass(stage.result, Package)
                    and stage.result.with_sources
                    and stage is getattr(component._recipe, "primary_stage", None)
                ):
                    sources.append(component.ref)
        if sources:
            self._context.graph.get(tuple(sources), with_sources=True)
        return tuple(cast(PackageT, item.result(stage)) for item, stage in matches.values())
