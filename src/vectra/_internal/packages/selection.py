"""Resolve compatible histories from published metadata, without installing artifacts."""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from functools import cached_property
from itertools import groupby
from typing import TYPE_CHECKING

from conan.tools.scm import Version  # type: ignore[import-untyped]

from ...api.errors import Conflict, InvalidPackage, NotFound
from ...api.records import Ref
from ...api.stages import LockedStages, MultiStageComponent, StagePins, merge_pins, stage_ref
from ..conan.registry import list_packages, require_binary
from .lookup import StoredPackage

if TYPE_CHECKING:
    from ...api.catalog import Catalog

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

    def __init__(self, catalog: Catalog, request: MultiStageComponent) -> None:
        self.catalog = catalog
        self.request = request
        self.stage = request.final_stage
        self.root = StagePins(
            primary=str(request.primary), package_id=request.package_id, stages={}
        )
        self._cache: dict[Ref, StagePins] = {}

    def _read(self, name: str, ref: Ref, *, pinned: str | None = None) -> StagePins:
        if ref in self._cache:
            return self._cache[ref]
        package = StoredPackage(self.catalog, ref)
        with _unique_release():
            recipe = package.recipe()
        record = recipe.record
        history = record.lineage
        if history is None:
            raise InvalidPackage(f"Missing stage lineage for {ref}")
        if record.primary_ref != self.request.primary:
            raise Conflict(
                f"{ref} belongs to {record.primary_ref}, expected {self.request.primary}"
            )
        if isinstance(record.payload, Mapping) and record.payload.get("stage", name) != name:
            raise InvalidPackage(f"{ref} is not a {name} result")
        self._check_history(name, history)
        with _unique_release():
            binary = pinned or package.binary(recipe)
        result = history.model_copy(update={"stages": merge_pins(history.stages, {name: binary})})
        self._cache[ref] = result
        self._cache[record.ref] = result
        return result

    def _check_history(self, name: str, history: StagePins) -> None:
        self.root.merge(history)
        expected = self.request.ancestors[name]
        if history.stages.keys() != expected:
            raise InvalidPackage(
                f"Published inputs for {name} disagree with the flow graph: "
                f"expected {sorted(expected)}, got {sorted(history.stages)}"
            )
        for key, binary in history.stages.items():
            if stage_ref(binary).package_name != self.request.packages.get(key):
                raise InvalidPackage(f"Unexpected package for {key}: {binary}")

    @cached_property
    def _constraints(self) -> StagePins:
        pins = self.root
        for name, version in self.request.constraints.items():
            ref = Ref(f"{self.request.packages[name]}/{version}")
            pins = pins.merge(self._read(name, ref))
        return pins

    def _locked(self, lock: StagePins, *, partial: bool = False) -> StagePins:
        self.root.merge(lock)
        self._validate_constraints(lock, partial=partial)
        verified = self.root
        for name in dict.fromkeys([self.stage, *lock.stages]):
            if name not in lock.stages:
                continue
            binary = lock.stages[name]
            ref = stage_ref(binary)
            if ref.package_name != self.request.packages.get(name):
                raise Conflict(f"Unexpected locked {name} package {ref}")
            require_binary(self.catalog._client, binary)
            if name not in verified.stages:
                verified = verified.merge(self._read(name, ref, pinned=binary))
        if verified != lock:
            raise Conflict(f"Incomplete or inconsistent locked history for {lock.primary}")
        return lock

    def _validate_constraints(self, lock: StagePins, *, partial: bool) -> None:
        for name, version in self.request.constraints.items():
            if partial and name not in lock.stages:
                continue
            if name not in lock.stages or stage_ref(lock.stages[name]).version != version:
                raise Conflict(
                    f"Locked selection for {self.request.primary} conflicts with {name}/{version}"
                )
        if not partial and self.stage not in lock.stages:
            raise Conflict(f"Missing locked stage {self.stage} for {self.request.primary}")

    @cached_property
    def versions(self) -> list[Ref]:
        package = self.request.packages[self.stage]
        # Fetch revisions only for versions we actually examine.
        entries = list_packages(self.catalog._client, f"{package}/*")
        refs = (Ref(key) for key in entries if key.startswith(f"{package}/") and "@" not in key)
        return sorted(refs, key=_version, reverse=True)

    def _candidate(
        self, ref: Ref, fixed: StagePins | None = None
    ) -> tuple[Ref, StagePins | None, str]:
        try:
            choice = (fixed or self._constraints).merge(self._read(self.stage, ref))
            self._validate_constraints(choice, partial=True)
        except Conflict as error:
            log.debug("Skipping %s: %s", ref, error)
            return ref, None, str(error)
        return ref, choice, ""

    def candidates(self) -> Iterator[tuple[Ref, StagePins | None, str]]:
        """Yield compatible histories and an explanation for each rejected version."""
        return map(self._candidate, self.versions)

    def resolve(self, lock: StagePins | LockedStages | None) -> StagePins:
        if isinstance(lock, LockedStages):
            if set(self.request.targets) - lock.stages.keys():
                raise Conflict(f"Missing expected stages in vectra.lock for {lock.primary}")
            return self._locked(lock.require(self.stage), partial=True)
        if lock is not None:
            return self._locked(lock)
        pins = self._constraints
        if self.stage in pins.stages:
            return pins
        choice = self._latest(pins)
        if choice is not None:
            return choice
        raise NotFound(
            f"No compatible {self.stage} for {self.request.primary} "
            f"(package ID {self.request.package_id}, constraints {dict(self.request.constraints)})"
        )

    def _latest(self, pins: StagePins) -> StagePins | None:
        for _, group in groupby(self.versions, key=_version):
            choices = (self._candidate(ref, pins) for ref in group)
            matches = [choice for _, choice, _ in choices if choice is not None]
            if len(matches) > 1:
                versions = [item.stages[self.stage] for item in matches]
                raise Conflict(f"Specify an exact version of {self.stage}: {versions}")
            if matches:
                log.info("Selected %s", matches[0].stages[self.stage])
                return matches[0]
        return None

    def freeze(self, locked: LockedStages | None, *, update: bool) -> LockedStages:
        pins = self.root
        if locked is not None:
            if set(locked.stages) != set(self.request.targets):
                raise Conflict(f"Stage set changed for {locked.primary}. Run stage-lock --refresh")
            pins = self._locked(locked.pins(), partial=True)
            if not update:
                return locked
        previous = pins.stages
        pins = self._fill(pins)
        for name in pins.stages.keys() - previous.keys():
            require_binary(self.catalog._client, pins.stages[name])
        return LockedStages(
            primary=pins.primary,
            package_id=pins.package_id,
            stages={name: pins.stages.get(name) for name in self.request.targets},
        )

    def _fill(self, pins: StagePins) -> StagePins:
        # Exact constraints take priority, then prefer the final result and
        # its published history over newer, unfinished branches.
        for name, version in self.request.constraints.items():
            if name not in pins.stages:
                ref = Ref(f"{self.request.packages[name]}/{version}")
                if list_packages(self.catalog._client, f"{ref}#*"):
                    pins = pins.merge(self._read(name, ref))
        for name in dict.fromkeys((self.stage, *reversed(self.request.targets))):
            if name in pins.stages or name in self.request.constraints:
                continue
            view = (
                self
                if name == self.stage
                else StageResolver(self.catalog, replace(self.request, final_stage=name))
            )
            pins = view._latest(pins) or pins
        self._validate_constraints(pins, partial=True)
        return pins
