"""Resolve compatible histories from published metadata, without installing artifacts."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import groupby
from typing import TYPE_CHECKING

from conan.tools.scm import Version  # type: ignore[import-untyped]

from ...api.errors import Conflict, InvalidPackage, NotFound
from ...api.records import Ref
from ...api.stages import ComponentStages, LockedStages, StagePins
from ...api.stages.lock import stage_ref
from ..conan.registry import list_packages, require_binary
from .lookup import StoredPackage

if TYPE_CHECKING:
    from ...api.catalog import Catalog
    from ...api.records import Record
    from ...api.runtime import Stage

log = logging.getLogger(__name__)


def _version(ref: Ref) -> Version:
    return Version(ref.version)


@contextmanager
def _unique_release() -> Iterator[None]:
    # Only incompatible histories may be skipped. Ambiguous registry entries are fatal.
    try:
        yield
    except Conflict as error:
        raise InvalidPackage(str(error)) from error


class StageResolver:
    """One resolution or inspection of a flow-defined stage."""

    def __init__(self, catalog: Catalog, request: ComponentStages) -> None:
        self.catalog = catalog
        self.request = request
        self.stage = request.final_stage
        self.root = StagePins(
            primary=str(request.primary), package_id=request.package_id, stages={}
        )
        self.history = _StageHistory(request, self.root)
        self._cache: dict[Ref, StagePins] = {}
        self._records: dict[Ref, Record] = {}

    def _read(self, name: str, ref: Ref, *, pinned: str | None = None) -> StagePins:
        if ref in self._cache:
            return self._cache[ref]
        package = StoredPackage(self.catalog, ref)
        with _unique_release():
            recipe = package.recipe()
        record = recipe.record
        history = self.history.for_result(name, record)
        with _unique_release():
            binary = pinned or package.binary(recipe)
        result = history.with_stage(name, binary)
        self._records[record.ref] = record
        self._cache[ref] = result
        self._cache[record.ref] = result
        return result

    def _merge_constraint(self, name: str, ref: Ref, pins: StagePins) -> StagePins:
        candidate = self._read(name, ref)
        self._check_branch(name, candidate, pins)
        return pins.merge(candidate)

    @cached_property
    def _constraints(self) -> StagePins:
        pins = self.root
        for name, version in self.request.constraints.items():
            ref = Ref(f"{self.request.packages[name]}/{version}")
            pins = self._merge_constraint(name, ref, pins)
        return pins

    def _locked(self, lock: StagePins, *, partial: bool = False) -> StagePins:
        self.root.merge(lock)
        self._validate_constraints(lock, partial=partial)
        verified = self.root
        for binary in lock.stages.values():
            require_binary(self.catalog._client, binary)
        # A result can pin predecessors that no longer exist in the current flow.
        for name in dict.fromkeys((self.stage, *reversed(self.request.ancestors))):
            if name not in lock.stages or name in verified.stages:
                continue
            binary = lock.stages[name]
            ref = self.history.locked_result(name, binary)
            # A snapshot can include independent side results. Their roles in
            # today's graph do not introduce new edges into a published result.
            verified = verified.merge(self._read(name, ref, pinned=binary))
        if verified != lock:
            raise Conflict(f"Incomplete or inconsistent locked history for {lock.primary}")
        return lock

    def _validate_constraints(self, lock: StagePins, *, partial: bool) -> None:
        lock.check_versions(self.request.constraints, partial=partial)
        if not partial and self.stage not in lock.stages:
            raise Conflict(f"Missing locked stage {self.stage} for {self.request.primary}")

    @cached_property
    def versions(self) -> list[Ref]:
        package = self.request.packages[self.stage]
        # Fetch revisions only for versions we actually examine.
        entries = list_packages(self.catalog._client, f"{package}/*")
        refs = (Ref(key) for key in entries if key.startswith(f"{package}/") and "@" not in key)
        return sorted(refs, key=_version, reverse=True)

    def _check_branch(self, stage: str, candidate: StagePins, previous: StagePins) -> None:
        ancestors = self.request.ancestors[stage]
        missing = (
            ancestors.intersection(previous.stages.keys() | self.request.constraints.keys())
            - candidate.stages.keys()
        )
        if missing:
            raise Conflict(f"{stage} bypasses required stages: {sorted(missing)}")

    def _candidate(
        self, ref: Ref, fixed: StagePins | None = None, consumer: Stage | None = None
    ) -> tuple[Ref, StagePins | None, str]:
        try:
            candidate = self._read(self.stage, ref)
            previous = fixed or self._constraints
            self._check_branch(self.stage, candidate, previous)
            choice = previous.merge(candidate)
            self._validate_constraints(choice, partial=True)
            if consumer is not None:
                self._check_input(consumer, self.stage, candidate.stages[self.stage])
        except Conflict as error:
            log.debug("Skipping %s: %s", ref, error)
            return ref, None, str(error)
        return ref, choice, ""

    def candidates(self) -> Iterator[tuple[Ref, StagePins | None, str]]:
        """Yield compatible histories and an explanation for each rejected version."""
        return map(self._candidate, self.versions)

    def resolve(self, lock: StagePins | LockedStages | None) -> StagePins:
        if lock is not None:
            return self._resolve_locked(lock)
        pins = self._constraints
        choice = pins if self.stage in pins.stages else self._latest(pins)
        if choice is not None:
            self.request.check_selection(choice.stages.keys())
            return choice
        raise NotFound(
            f"No compatible {self.stage} for {self.request.primary} "
            f"(package ID {self.request.package_id}, constraints {dict(self.request.constraints)})"
        )

    def _resolve_locked(self, lock: StagePins | LockedStages) -> StagePins:
        self.request.check_selection(lock.stages.keys())
        if isinstance(lock, StagePins):
            return self._locked(lock)
        if self.request.constraints.keys() - lock.stages.keys():
            raise Conflict(f"Missing expected stages in components.lock for {lock.primary}")
        return self._locked(lock.require(self.stage), partial=True)

    def _check_input(self, consumer: Stage, name: str, binary: str) -> None:
        """Check prospective edges only while assembling an unfinished handoff."""
        if consumer.check_input is None:
            return
        producer = self.request.definitions[name]
        ref = stage_ref(binary)
        record = self._records.get(ref) or StoredPackage(self.catalog, ref).recipe().record
        consumer.check_input(producer.wrap(record))

    def _latest(self, pins: StagePins, *, consumer: Stage | None = None) -> StagePins | None:
        for _, group in groupby(self.versions, key=_version):
            choices = (self._candidate(ref, pins, consumer) for ref in group)
            matches = [choice for _, choice, _ in choices if choice is not None]
            if len(matches) > 1:
                versions = [item.stages[self.stage] for item in matches]
                raise Conflict(f"Specify an exact version of {self.stage}: {versions}")
            if matches:
                log.info("Selected %s", matches[0].stages[self.stage])
                return matches[0]
        return None

    def refresh(self, previous: LockedStages) -> LockedStages:
        """Keep the primary configuration and require a completed replacement."""
        self.root.merge(previous.pins())
        selected = self.freeze(None, update=False)
        if selected.stages[self.stage] is None:
            name = self.request.primary.package_name
            raise InvalidPackage(f"No compatible {self.stage} for {name}. Lock unchanged")
        return selected

    def freeze(self, locked: LockedStages | None, *, update: bool) -> LockedStages:
        pins = self.root
        if locked is not None:
            self.request.check_selection(locked.stages.keys())
            if set(locked.stages) != set(self.request.snapshot_names(locked.pins())):
                raise Conflict(f"Stage set changed for {locked.primary}. Run stage-lock --refresh")
            pins = self._locked(locked.pins(), partial=True)
            if not update:
                return locked
        previous = pins.stages
        pins = self._fill(pins)
        for name in pins.stages.keys() - previous.keys():
            require_binary(self.catalog._client, pins.stages[name])
        stages = {name: pins.stages.get(name) for name in self.request.snapshot_names(pins)}
        self.request.check_selection(stages.keys())
        return LockedStages(primary=pins.primary, package_id=pins.package_id, stages=stages)

    def _fill(self, pins: StagePins) -> StagePins:
        # Exact constraints take priority, then prefer the final result and
        # its published history over newer, unfinished branches.
        for name, version in self.request.constraints.items():
            if name not in pins.stages:
                ref = Ref(f"{self.request.packages[name]}/{version}")
                if list_packages(self.catalog._client, f"{ref}#*"):
                    pins = self._merge_constraint(name, ref, pins)
        pins = self._fill_missing(pins)
        self._validate_constraints(pins, partial=True)
        return pins

    def _fill_missing(self, pins: StagePins) -> StagePins:
        final = self.request.definitions.get(self.stage)
        parents = self.request.graph.get(self.stage, ())
        for name in dict.fromkeys((self.stage, *reversed(self.request.targets))):
            if (
                name in pins.stages
                or name in self.request.constraints
                or name not in self.request.snapshot_names(pins)
            ):
                continue
            view = (
                self
                if name == self.stage
                else self.catalog._stage_resolver(replace(self.request, final_stage=name))
            )
            pins = view._latest(pins, consumer=final if name in parents else None) or pins
            self._records.update(view._records)
        if final and self.stage not in pins.stages:
            self._check_partial_inputs(final, pins)
        return pins

    def _check_partial_inputs(self, final: Stage, pins: StagePins) -> None:
        # A constraint or another input's history may already have pinned a parent.
        for name in self.request.graph[self.stage]:
            if name in pins.stages:
                self._check_input(final, name, pins.stages[name])


@dataclass(frozen=True)
class _StageHistory:
    """Keep published results tied to the selected primary and Conan configuration."""

    request: ComponentStages
    root: StagePins

    def for_result(self, name: str, record: Record) -> StagePins:
        if record.primary_ref != self.request.primary:
            raise Conflict(
                f"{record.ref} belongs to {record.primary_ref}, expected {self.request.primary}"
            )
        if record.stage != name:
            raise InvalidPackage(f"{record.ref} is not a {name} result")
        if record.lineage is None:
            raise InvalidPackage(f"Missing stage lineage for {record.ref}")
        # A published result already records the inputs used by its producer.
        return self.root.merge(record.lineage)

    def locked_result(self, name: str, binary: str) -> Ref:
        ref = stage_ref(binary)
        if ref.package_name != self.request.packages.get(name):
            raise Conflict(f"Unexpected locked {name} package {ref}")
        return ref
