"""Frozen choices for a component and its published stage results."""

from __future__ import annotations

from collections.abc import KeysView, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import cached_property
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Literal, TypeVar

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing_extensions import Self

from .._internal.packages.references import Ref, binary_recipe
from .._internal.yaml import UniqueKeyLoader
from .errors import Conflict, InvalidPackage

if TYPE_CHECKING:
    from .catalog import Catalog
    from .records import JSON, Record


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


def stage_ref(binary: str) -> Ref:
    """Extract the exact recipe coordinates from a full binary reference."""
    recipe, _, suffix = binary.partition(":")
    return binary_recipe(recipe, suffix)


T = TypeVar("T")


def merge_pins(left: Mapping[str, T], right: Mapping[str, T]) -> dict[str, T]:
    for key in left.keys() & right.keys():
        if left[key] != right[key]:
            raise Conflict(f"Incompatible selections for {key}: {left[key]} and {right[key]}")
    return {**left, **right}


@dataclass(frozen=True)
class MultiStageComponent:
    """One resolved primary with flow-defined stages and a final handoff."""

    primary: Ref
    package_id: str
    final_stage: str
    packages: Mapping[str, str]
    constraints: Mapping[str, str] = field(default_factory=dict)
    graph: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    inputs: Mapping[str, InputGroups] = field(default_factory=dict)
    primary_stage: str = "primary"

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


class StagePins(BaseModel):
    """The primary identity and exact stage binaries in one compatible history."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    primary: str
    package_id: str = Field(pattern=r"^[a-z0-9]+$")
    stages: dict[str, str]

    @model_validator(mode="after")
    def _check(self) -> Self:
        root = Ref(self.primary)
        if not root.revision:
            raise ValueError(f"Expected an exact primary reference: {root}")
        for name, binary in self.stages.items():
            ref = stage_ref(binary)
            if not name or ref.package_name == root.package_name:
                raise ValueError(f"Invalid stage {name} for {root}: {binary}")
        return self

    def merge(self, other: StagePins) -> StagePins:
        if (self.primary, self.package_id) != (other.primary, other.package_id):
            raise Conflict(f"Incompatible primary configurations: {self} and {other}")
        return self.model_copy(update={"stages": merge_pins(self.stages, other.stages)})

    def result(self, catalog: Catalog, stage: str) -> Record:
        """Fetch just one selected binary, bypassing editable substitutions."""
        if stage not in self.stages:
            raise InvalidPackage(f"Missing stage {stage} for {self.primary}")
        return catalog.get(self.stages[stage])


class LockedStages(BaseModel):
    """A primary configuration and its published or pending results."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    primary: str
    package_id: str
    stages: dict[str, str | None]

    @model_validator(mode="after")
    def _check(self) -> Self:
        if "" in self.stages:
            raise ValueError("Empty stage name")
        self.pins()
        return self

    def pins(self) -> StagePins:
        return StagePins(
            primary=self.primary,
            package_id=self.package_id,
            stages={name: ref for name, ref in self.stages.items() if ref is not None},
        )

    def require(self, name: str) -> StagePins:
        if name not in self.stages:
            raise Conflict(f"Stage {name} is not declared in vectra.lock for {self.primary}")
        if self.stages[name] is None:
            raise InvalidPackage(
                f"{name} for {self.primary} was unavailable when locked. "
                "Run stage-lock --update in the primary project and republish it."
            )
        return self.pins()


class StageLock(BaseModel):
    """The snapshot owned by a primary recipe."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[2] = 2
    components: dict[str, LockedStages]

    @classmethod
    def load(cls, path: Path) -> Self:
        try:
            data = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)  # noqa: S506 - safe loader
            if not isinstance(data, dict) or "version" not in data:
                raise ValueError("Missing version")
            return cls.model_validate(data)
        except (ValueError, yaml.YAMLError, InvalidPackage) as error:
            raise InvalidPackage(f"Invalid stage lock {path}: {error}") from error

    def save(self, path: Path) -> None:
        text = yaml.safe_dump(self.model_dump(mode="json"), sort_keys=True)
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as out:
            temporary = Path(out.name)
            out.write(text)
        try:
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def stage_metadata(
    lineage: StagePins | None,
    selections: Mapping[str, StagePins],
    constraints: Mapping[str, Mapping[str, str]],
    lock: StageLock | None,
    *,
    primary: bool = False,
) -> dict[str, JSON]:
    data: dict[str, JSON] = {}
    if primary:
        data["primary"] = True
    if lineage:
        data["lineage"] = lineage.model_dump(mode="json")
    if selections:
        data["selected_stages"] = {
            name: p.model_dump(mode="json") for name, p in selections.items()
        }
    if constraints:
        data["stage_constraints"] = {name: dict(versions) for name, versions in constraints.items()}
    if lock is not None:
        data["stage_lock"] = lock.model_dump(mode="json")
    return data


@dataclass(frozen=True)
class StagePlan:
    """Use a local primary lock or the snapshot carried by a published primary."""

    components: Mapping[str, MultiStageComponent]
    path: Path | None = None
    inherited: Mapping[str, StagePins] = field(default_factory=dict)
    snapshot: StageLock | None = None

    def __post_init__(self) -> None:
        if self.path is not None and (self.snapshot is not None or self.inherited):
            raise InvalidPackage("A downstream stage cannot override the primary lock")
        for name, component in self.components.items():
            if name != component.primary.package_name:
                raise InvalidPackage(f"Expected {component.primary.package_name}, got {name}")

    def locked(self, *, exact: bool = True) -> Mapping[str, LockedStages]:
        lock = self.snapshot
        if self.path is not None and self.path.exists():
            lock = StageLock.load(self.path)
        if lock is None:
            return {}
        if self.components.keys() - lock.components.keys() or (
            exact and lock.components.keys() != self.components.keys()
        ):
            raise Conflict("Component set differs from vectra.lock. Run stage-lock --refresh")
        return lock.components

    def resolve(self, catalog: Catalog) -> dict[str, StagePins]:
        """Require only the result requested by the consuming operation."""
        locked = self.locked(exact=False)
        return {
            name: self._resolve_one(catalog, name, locked.get(name)) for name in self.components
        }

    def resolve_component(self, catalog: Catalog, name: str) -> StagePins:
        """Resolve only the component requested by a tool."""
        return self._resolve_one(catalog, name, self.locked(exact=False).get(name))

    def _resolve_one(self, catalog: Catalog, name: str, locked: LockedStages | None) -> StagePins:
        inherited = self.inherited.get(name)
        if locked is not None and inherited is not None:
            fixed = locked.pins()
            if fixed != fixed.merge(inherited):
                raise Conflict(f"Upstream uses results outside vectra.lock for {name}")
        return catalog.resolve_stages(self.components[name], lock=locked or inherited)

    def _refresh_component(self, catalog: Catalog, name: str) -> StageLock:
        """Replace one branch using the newest completed handoff for the same primary."""
        from .._internal.packages.selection import StageResolver

        if self.path is None or not self.path.exists():
            raise InvalidPackage("A component refresh requires an existing primary vectra.lock")
        if name not in self.components:
            raise InvalidPackage(f"Unknown component {name}")
        components = self.locked()
        request = self.components[name]
        resolver = StageResolver(catalog, request)
        resolver.root.merge(components[name].pins())
        selected = resolver.freeze(None, update=False)
        if selected.stages[request.final_stage] is None:
            raise InvalidPackage(f"No compatible {request.final_stage} for {name}. Lock unchanged")
        return StageLock(components={**components, name: selected})

    def freeze(
        self,
        catalog: Catalog,
        *,
        update: bool = False,
        refresh: bool = False,
        component: str | None = None,
    ) -> StageLock:
        """Create, validate, fill gaps or explicitly reselect all components."""
        from .._internal.packages.selection import StageResolver

        if self.path is None:
            raise InvalidPackage("Only a primary recipe can create vectra.lock")
        if update and refresh:
            raise InvalidPackage("Choose either --update or --refresh")
        if component is not None:
            if not refresh:
                raise InvalidPackage("--component requires --refresh")
            return self._refresh_component(catalog, component)
        locked = {} if refresh else self.locked()
        return StageLock(
            components={
                name: StageResolver(catalog, request).freeze(locked.get(name), update=update)
                for name, request in self.components.items()
            }
        )
