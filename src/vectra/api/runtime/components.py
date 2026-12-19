"""Component dependencies and their results within one tool invocation."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypeVar, cast, overload

from ..._internal.stages.component import stage_key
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
    _results: dict[str, InputPackage] = field(default_factory=dict, init=False, repr=False)

    @property
    def primary(self) -> Record:
        """Fetch the primary artifacts without requesting a source checkout."""
        return self._context._graph.artifact(self.ref)

    @overload
    def result(self, stage: Stage[ResultT]) -> ResultT: ...

    @overload
    def result(self, stage: str) -> InputPackage: ...

    def result(self, stage: Stage | str) -> InputPackage:
        """Fetch the primary or a selected downstream stage by name."""
        name = stage_key(stage)
        producer = self._producer(name)
        if not isinstance(stage, str):
            stage._check_result_type(producer.result)
        if name not in self._results:
            self._results[name] = self._load(producer)
        return self._results[name]

    def _producer(self, name: str) -> Stage:
        primary = getattr(self._recipe, "primary_stage", None)
        if primary is not None and primary.name == name:
            return self._recipe.primary_stage
        component = self.ref.package_name
        request = self._context._stage_plan.request(component)
        producer = request.definitions.get(name)
        if producer is None:
            raise InvalidPackage(f"Unknown stage {name!r} for {component}")
        return producer

    def _load(self, stage: Stage) -> InputPackage:
        if stage is getattr(self._recipe, "primary_stage", None):
            if issubclass(stage.result, Package):
                if stage.result.with_sources:
                    self._context.graph.get((self.ref,), with_sources=True)
                result: Package = stage.result(self.primary)
                return result
            return self.primary
        name = self.ref.package_name
        pins = self._context._pins(name)
        package = stage._wrap(pins.result(self._context.catalog, stage.name))
        self._context._selected_stages[name] = pins
        return package

    def _match(self, kind: type) -> Stage | None:
        """An explicit downstream request takes precedence over the primary."""
        primary: Stage | None = getattr(self._recipe, "primary_stage", None)
        if primary and not issubclass(primary.result, kind):
            primary = None
        if not any(issubclass(s.result, kind) for s in self._recipe.stages):
            return primary
        name = self.ref.package_name
        plan = self._context._stage_plan
        if primary and name not in plan.components:
            return primary
        return plan.request(name).producer(kind, self._context._pins(name), primary)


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
                if issubclass(stage.result, Package) and stage.result.with_sources:
                    sources.append(component.ref)
        if sources:
            self._context.graph.get(tuple(sources), with_sources=True)
        return tuple(cast(PackageT, item.result(stage)) for item, stage in matches.values())
