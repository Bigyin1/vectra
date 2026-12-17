"""Component graph, permitted inputs and final result."""

from __future__ import annotations

from collections.abc import Iterator, KeysView, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import cached_property
from graphlib import CycleError, TopologicalSorter
from typing import TYPE_CHECKING

from typing_extensions import Self

from ..._internal.packages.references import Ref
from ..errors import InvalidPackage
from .lock import LockedStages, StagePins

if TYPE_CHECKING:
    from ..catalog import Catalog
    from ..recipes import ComponentRecipe
    from ..records import Record


InputGroups = tuple[tuple[str, ...], ...]


def stage_key(name: str) -> str:
    """Use a string enum's value also on Python 3.10."""
    return str(name.value) if isinstance(name, Enum) else name


def validate_inputs(stage: str, groups: InputGroups, actual: KeysView[str]) -> None:
    if len(actual) != len(groups) or any(len(actual & set(group)) != 1 for group in groups):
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
class MultiStageComponent:
    """One resolved primary with flow-defined stages and a final handoff."""

    primary: Ref
    package_id: str
    final_stage: str
    packages: Mapping[str, str]
    constraints: Mapping[str, str] = field(default_factory=dict)
    graph: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @classmethod
    def from_recipe(
        cls,
        recipe: type[ComponentRecipe],
        ref: Ref,
        package_id: str,
        constraints: Mapping[str, str],
    ) -> Self:
        """Derive package names and permitted direct inputs from a primary recipe."""
        stages = recipe.stage_recipes()
        if not stages:
            raise InvalidPackage(f"Missing stage recipes for {ref}")
        names = {stage_key(item.stage): item for item in stages}
        primary = stage_key(stages[0].primary_stage)
        if len(names) != len(stages) or primary in names:
            raise InvalidPackage(f"Duplicate stage for {ref}")
        inputs = {}
        packages = {}
        for key, stage in names.items():
            if not stage.inputs or stage.primary_stage != primary or stage.result.stage != key:
                raise InvalidPackage(f"Inconsistent primary or result for {key} of {ref}")
            groups = stage.input_types()
            inputs[key] = tuple(tuple(group) for group in groups)
            packages[key] = stage.package_name(ref.package_name, key)
        return cls(
            ref,
            package_id,
            stage_key(recipe.final_stage),
            packages,
            constraints,
            graph=_RecipeGraph(inputs, primary),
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
        """Only published stages can select an alternative predecessor."""
        needed = {self.final_stage, *self.constraints}
        for stage in reversed(self.ancestors):
            if stage in needed:
                needed.update(self._predecessors(stage, pins))
        return tuple(stage for stage in self.ancestors if stage in needed)

    def _predecessors(self, stage: str, pins: StagePins | None) -> tuple[str, ...]:
        if stage not in self.inputs:
            return self.graph.get(stage, ())
        selected = pins.stages if pins is not None and stage in pins.stages else {}
        return tuple(
            name
            for group in self.inputs[stage]
            for name in group
            if len(group) == 1 or name in selected
        )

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
        unknown = {self.final_stage, *self.constraints, *self.ancestors} - self.packages.keys()
        if unknown:
            raise InvalidPackage(f"Unknown stages for {self.primary}: {sorted(unknown)}")
        for stage, version in self.constraints.items():
            ref = Ref(f"{self.packages[stage]}/{version}")
            if ref.revision:
                raise InvalidPackage(f"Expected a stage version for {stage}, got {version}")
