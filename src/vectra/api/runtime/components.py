"""Component dependencies and their results within one tool invocation."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypeVar, cast, overload

from ..._internal.stages.component import stage_key
from ..errors import InvalidPackage
from ..rtl import RtlPackage
from .outputs import StagePackage

if TYPE_CHECKING:
    from ..._internal.stages import StagePins
    from ..recipes import ComponentRecipe
    from ..records import Record, Ref
    from .context import RecipeContext
    from .definition import Stage


ResultT = TypeVar("ResultT", bound=StagePackage)
PackageT = TypeVar("PackageT", bound=RtlPackage | StagePackage)


@dataclass(frozen=True)
class Component:
    """One dependency of the primary, including results from its selected history."""

    ref: Ref
    _context: RecipeContext = field(repr=False)
    _recipe: ComponentRecipe = field(repr=False)
    _results: dict[str, StagePackage] = field(default_factory=dict, init=False, repr=False)

    @property
    def primary(self) -> Record:
        """Fetch the primary artifacts without requesting a source checkout."""
        return self._context._graph.artifact(self.ref)

    @overload
    def result(self, stage: Stage[ResultT]) -> ResultT: ...

    @overload
    def result(self, stage: str) -> StagePackage: ...

    def result(self, stage: Stage | str) -> StagePackage:
        """Fetch a named result or predecessor, using the command's component selection."""
        name = stage_key(stage)
        component = self.ref.package_name
        request = self._context._stage_plan.request(component)
        producer = request.definitions.get(name)
        if producer is None:
            raise InvalidPackage(f"Unknown stage {name!r} for {component}")
        if not isinstance(stage, str):
            stage._check_result_type(producer.result)
        return self._load(producer, self._context._pins(component))

    def _by_type(self, kind: type[StagePackage]) -> StagePackage:
        name = self.ref.package_name
        request = self._context._stage_plan.request(name)
        pins = self._context._pins(name)
        return self._load(request.producer(kind, pins), pins)

    def _load(self, stage: Stage, pins: StagePins) -> StagePackage:
        if stage.name not in self._results:
            record = pins.result(self._context.catalog, stage.name)
            self._results[stage.name] = stage._wrap(record)
            self._context._selected_stages[self.ref.package_name] = pins
        return self._results[stage.name]


class Components(Mapping[str, Component]):
    """Look up one component by Conan name or collect matching packages across components."""

    def __init__(self, context: RecipeContext, items: Mapping[str, Component]) -> None:
        self._context = context
        self._items = items
        self._packages: dict[tuple[Ref, type], RtlPackage | StagePackage] = {}

    def __getitem__(self, name: str) -> Component:
        return self._items[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def all(self, package_type: type[PackageT], *others: type[PackageT]) -> tuple[PackageT, ...]:
        """Collect in graph order, batching source checkouts and deduplicating concrete results."""
        matches = []
        missing: dict[type[PackageT], list[Ref]] = {}
        for component in self.values():
            for kind in (package_type, *others):
                if not kind._matches(component._recipe):
                    continue
                key = component.ref, kind
                matches.append(key)
                if key not in self._packages:
                    missing.setdefault(kind, []).append(component.ref)
        for kind, refs in missing.items():
            self._load(kind, tuple(refs))
        packages = (cast(PackageT, self._packages[key]) for key in matches)
        return tuple({(item.ref, type(item)): item for item in packages}.values())

    def _load(self, kind: type[PackageT], refs: tuple[Ref, ...]) -> None:
        if issubclass(kind, StagePackage):
            for ref in refs:
                self._packages[ref, kind] = self[ref.package_name]._by_type(kind)
        else:
            for record in kind._records(self._context._graph, refs):
                self._packages[record.ref, kind] = kind(record)
