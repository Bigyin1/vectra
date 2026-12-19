"""Component graph, permitted inputs and final result."""

from __future__ import annotations

from collections.abc import Iterator, KeysView, Mapping, Set
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import cached_property
from graphlib import CycleError, TopologicalSorter
from typing import TYPE_CHECKING

from typing_extensions import Self

from ..._internal.packages.references import Ref
from ..errors import Conflict, InvalidPackage
from .lock import LockedStages, StagePins

if TYPE_CHECKING:
    from ..catalog import Catalog
    from ..recipes import ComponentRecipe
    from ..records import Record
    from ..runtime import Stage


InputGroups = tuple[tuple[str, ...], ...]


def stage_key(name: str | Stage) -> str:
    """Use a string enum's value also on Python 3.10."""
    if not isinstance(name, str):
        from ..runtime import Stage

        if not isinstance(name, Stage):
            raise InvalidPackage(f"Expected a stage or stage name, got {name!r}")
        return name.name
    return str(name.value) if isinstance(name, Enum) else name


def validate_inputs(stage: str, groups: InputGroups, actual: Set[str]) -> None:
    matched = [actual & set(group) for group in groups]
    if (
        len(actual) != len(groups)
        or any(len(group) != 1 for group in matched)
        or {name for group in matched for name in group} != actual
    ):
        expected = tuple(" or ".join(group) for group in groups)
        raise InvalidPackage(
            f"Stage {stage!r} requires upstream stages {expected}, got {tuple(actual)}"
        )


class _RecipeGraph(Mapping[str, tuple[str, ...]]):
    """Expose the possible parents of each stage from the declared input slots."""

    def __init__(self, inputs: dict[str, InputGroups], primary: str) -> None:
        self.inputs = inputs
        self.primary = primary

    def __iter__(self) -> Iterator[str]:
        return iter(self.inputs)

    def __len__(self) -> int:
        return len(self.inputs)

    def __getitem__(self, stage: str) -> tuple[str, ...]:
        return tuple(name for group in self.inputs[stage] for name in group if name != self.primary)


@dataclass(frozen=True)
class ComponentStages:
    """One resolved primary with flow-defined stages and a final handoff."""

    primary: Ref
    package_id: str
    final_stage: str
    packages: Mapping[str, str]
    constraints: Mapping[str, str] = field(default_factory=dict)
    graph: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    definitions: Mapping[str, Stage] = field(default_factory=dict, repr=False)
    finals: frozenset[str] = frozenset()

    @classmethod
    def from_recipe(
        cls,
        recipe: type[ComponentRecipe],
        ref: Ref,
        package_id: str,
        constraints: Mapping[str, str],
        *,
        final: str | Stage | None = None,
    ) -> Self:
        """Build the possible graph. Only project recipes choose actual edges."""
        stages = recipe.producers()
        primary = recipe.primary_stage.name
        definitions = {s.name: s for s in recipe.stages}
        finals = {s.name for s in recipe.final_stages}
        if len(finals) == 1 and final is None:
            final = next(iter(finals))
        if final is None or stage_key(final) not in finals:
            raise InvalidPackage(
                f"Set dependency_finals for {ref.package_name} to one of {sorted(finals)}"
            )
        selected = stage_key(final)
        if other := (constraints.keys() & finals) - {selected}:
            raise InvalidPackage(f"{selected} conflicts with constraints for {sorted(other)}")
        inputs = {s.name: s.providers(stages) for s in recipe.stages}
        return cls(
            ref,
            package_id,
            selected,
            {key: recipe.package_name(ref.package_name, key) for key in definitions},
            constraints,
            graph=_RecipeGraph(inputs, primary),
            definitions=definitions,
            finals=frozenset(finals),
        )

    def producer(self, kind: type, pins: StagePins) -> Stage:
        """Prefer the selected final, then look for one compatible intermediate."""
        choices = [s for s in self.definitions.values() if issubclass(s.result, kind)]
        matches = [s for s in choices if s.name in pins.stages]
        for stage in matches:
            if stage.name == self.final_stage:
                return stage
        if not matches:
            names = " or ".join(s.name for s in choices)
            raise InvalidPackage(f"Missing stage {names} for {self.primary}")
        if len(matches) != 1:
            raise InvalidPackage(f"Ambiguous {kind.__name__} in selected stages of {self.primary}")
        return matches[0]

    def check_selection(self, names: KeysView[str]) -> None:
        """A missing final still has a named null entry in the lock."""
        if self.final_stage in self.finals and names & self.finals != {self.final_stage}:
            raise Conflict(
                f"Expected {self.final_stage} for {self.primary}. "
                f"Run stage-lock --refresh --component {self.primary.package_name}"
            )

    @property
    def inputs(self) -> Mapping[str, InputGroups]:
        return self.graph.inputs if isinstance(self.graph, _RecipeGraph) else {}

    @property
    def primary_stage(self) -> str:
        return self.graph.primary if isinstance(self.graph, _RecipeGraph) else "primary"

    @cached_property
    def ancestors(self) -> dict[str, set[str]]:
        """Transitive inputs in dependency order. A source node consumes the primary."""
        sorter: TopologicalSorter[str] = TopologicalSorter(self.graph)
        for stage in self.packages:
            sorter.add(stage)
        result: dict[str, set[str]] = {}
        try:
            for stage in sorter.static_order():
                parents = self.graph.get(stage, ())
                result[stage] = set(parents).union(*(result[parent] for parent in parents))
        except CycleError as error:
            raise InvalidPackage(
                f"Cyclic stage graph for {self.primary}: {error.args[1]}"
            ) from error
        return result

    @property
    def targets(self) -> tuple[str, ...]:
        """Only stages needed for the final result and explicit constraints."""
        return self.snapshot_names()

    def snapshot_names(self, pins: StagePins | None = None) -> tuple[str, ...]:
        """Use the current graph only for stages that have yet to be published."""
        published = pins.stages if pins is not None else {}
        needed = {self.final_stage, *self.constraints, *published}
        for stage in reversed(self.ancestors):
            if stage not in needed or stage in published:
                continue
            if stage in self.inputs:
                needed.update(group[0] for group in self.inputs[stage] if len(group) == 1)
            else:
                needed.update(self.graph.get(stage, ()))
        current = tuple(stage for stage in self.ancestors if stage in needed)
        return (*current, *(stage for stage in published if stage not in self.ancestors))

    def __post_init__(self) -> None:
        if not self.primary.revision:
            raise InvalidPackage(f"Stage selection needs a published primary: {self.primary}")
        self._check_packages()
        self._check_constraints()

    def result(
        self, catalog: Catalog, stage: str | None = None, *, lock: LockedStages | None = None
    ) -> Record:
        """Fetch the final result or a specific intermediate stage."""
        # A partial snapshot can already pin an intermediate before the final release.
        target = self
        if stage is not None and lock is not None and lock.stages.get(self.final_stage) is None:
            target = replace(self, final_stage=stage)
        pins = catalog.resolve_stages(target, lock=lock)
        return pins.result(catalog, self.final_stage if stage is None else stage_key(stage))

    def _check_packages(self) -> None:
        if len(set(self.packages.values())) != len(self.packages):
            raise InvalidPackage("Each stage needs distinct package coordinates")
        for package in self.packages.values():
            ref = Ref.from_fields(package, self.primary.version)
            if ref.package_name == self.primary.package_name:
                raise InvalidPackage(f"Invalid stage package {package} for {self.primary}")

    def _check_constraints(self) -> None:
        unknown = {
            self.final_stage,
            *self.finals,
            *self.constraints,
            *self.ancestors,
        } - self.packages.keys()
        if unknown:
            raise InvalidPackage(f"Unknown stages for {self.primary}: {sorted(unknown)}")
        for stage, version in self.constraints.items():
            ref = Ref(f"{self.packages[stage]}/{version}")
            if ref.revision:
                raise InvalidPackage(f"Expected a stage version for {stage}, got {version}")
