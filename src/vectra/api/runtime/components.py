"""Component dependencies and their results within one tool invocation."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, TypeVar, overload

from ..errors import InvalidPackage
from ..records import Record
from .definition import InputPackage, Stage

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
    from ..._internal.stages import StagePins
    from ..recipes import Component
    from ..records import Ref
    from .context import RecipeContext


ResultT = TypeVar("ResultT", bound=InputPackage)


@dataclass(frozen=True)
class Dependency:
    """One dependency of the primary, including results from its selected history."""

    ref: Ref
    _context: RecipeContext = field(repr=False)
    component_type: Component
    _results: dict[str, InputPackage] = field(default_factory=dict, init=False, repr=False)

    @property
    def primary_stage(self) -> Stage:
        return self.component_type.primary

    @property
    def final_stage(self) -> Stage:
        return self.component_type.final or self.primary_stage

    @property
    def dependencies(self) -> tuple[Dependency, ...]:
        """Direct component edges without fetching any artifacts."""
        return self._context.components._children(self.ref)

    @property
    def primary(self) -> Record:
        """Fetch the primary artifacts without requesting a source checkout."""
        return self._context.graph.artifact(self.ref)

    @cached_property
    def _pins(self) -> StagePins | None:
        plan = self._context._stage_plan
        name = self.ref.package_name
        if name not in plan.components:
            return None
        return plan.resolve_component(self._context.catalog, name)

    @property
    def selected_stages(self) -> frozenset[str]:
        """Names selected in this history, without installing result binaries."""
        names = self._pins.stages if self._pins is not None else ()
        return frozenset((self.primary_stage.name, *names))

    @overload
    def result(self, stage: Stage[ResultT]) -> ResultT: ...

    @overload
    def result(self, stage: None = None) -> InputPackage: ...

    def result(self, stage: Stage | None = None) -> InputPackage:
        """Read the default result or a concrete stage from the same history."""
        if stage is None:
            stage = self.final_stage
        if not isinstance(stage, Stage):
            raise InvalidPackage(f"Pass a Stage object for {self.ref}, got {stage!r}")
        for endpoint in (self.primary_stage, self.final_stage):
            if stage.name == endpoint.name:
                stage._check_result_type(endpoint.result)
                stage = endpoint
                break
        if stage.name not in self._results:
            self._results[stage.name] = self._load(stage)
        package = self._results[stage.name]
        stage._check_result_type(type(package))
        return package

    def _load(self, stage: Stage) -> InputPackage:
        if stage is self.component_type.primary:
            primary: InputPackage = stage._load(self._context.graph, self.ref)
            return primary
        name = self.ref.package_name
        pins = self._pins
        if pins is None or stage.name not in pins.stages:
            available = ", ".join(sorted(self.selected_stages))
            raise InvalidPackage(
                f"Missing stage {stage.name} for {self.ref}. Selected stages: {available}. "
                "Check component_results or run stage-lock --update"
            )
        record = pins.result(self._context.catalog, stage.name, with_sources=stage._with_sources)
        package = stage._wrap(record)
        self._context._selected_stages[name] = pins
        return package


class Components(Mapping[str, Dependency]):
    """The primary dependency graph, keyed by Conan name and ordered leaves first."""

    def __init__(self, context: RecipeContext, items: Mapping[str, Dependency]) -> None:
        self._context = context
        self._items = items

    def __getitem__(self, name: str) -> Dependency:
        return self._items[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def _children(self, parent: Ref) -> tuple[Dependency, ...]:
        return tuple(
            self[record.ref.package_name]
            for record in self._context.graph.dependencies(parent)
            if record.ref.package_name in self
        )

    @property
    def direct(self) -> tuple[Dependency, ...]:
        return self._children(self._context.graph.root_ref)

    def topological(
        self, *, stop_at: Callable[[Dependency], bool] | None = None
    ) -> tuple[Dependency, ...]:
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
