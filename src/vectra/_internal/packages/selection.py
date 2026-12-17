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
from ...api.stages import LockedStages, MultiStageComponent, StagePins
from ...api.stages.component import validate_inputs
from ...api.stages.lock import stage_ref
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
        self.history = _StageHistory(request, self.root)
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
        if record.stage != name:
            raise InvalidPackage(f"{ref} is not a {name} result")
        self.history.validate(name, history, recipe.data["vectra"])
        with _unique_release():
            binary = pinned or package.binary(recipe)
        result = history.with_stage(name, binary)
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
        for name in dict.fromkeys([self.stage, *lock.stages]):
            if name not in lock.stages:
                continue
            binary = lock.stages[name]
            ref = stage_ref(binary)
            if ref.package_name != self.request.packages.get(name):
                raise Conflict(f"Unexpected locked {name} package {ref}")
            require_binary(self.catalog._client, binary)
            if name not in verified.stages:
                candidate = self._read(name, ref, pinned=binary)
                self._check_branch(name, candidate, lock)
                verified = verified.merge(candidate)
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
        self, ref: Ref, fixed: StagePins | None = None
    ) -> tuple[Ref, StagePins | None, str]:
        try:
            candidate = self._read(self.stage, ref)
            previous = fixed or self._constraints
            self._check_branch(self.stage, candidate, previous)
            choice = previous.merge(candidate)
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
            if set(locked.stages) != set(self.request.snapshot_names(locked.pins())):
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
            stages={name: pins.stages.get(name) for name in self.request.snapshot_names(pins)},
        )

    def _fill(self, pins: StagePins) -> StagePins:
        # Exact constraints take priority, then prefer the final result and
        # its published history over newer, unfinished branches.
        for name, version in self.request.constraints.items():
            if name not in pins.stages:
                ref = Ref(f"{self.request.packages[name]}/{version}")
                if list_packages(self.catalog._client, f"{ref}#*"):
                    pins = self._merge_constraint(name, ref, pins)
        for name in dict.fromkeys((self.stage, *reversed(self.request.targets))):
            if name in pins.stages or name in self.request.constraints:
                continue
            view = (
                self
                if name == self.stage
                else self.catalog._stage_resolver(replace(self.request, final_stage=name))
            )
            pins = view._latest(pins) or pins
        self._validate_constraints(pins, partial=True)
        return pins


@dataclass(frozen=True)
class _StageHistory:
    """Check a published history against a flow without querying Conan."""

    request: MultiStageComponent
    root: StagePins

    def _check_inputs(self, name: str, history: StagePins, metadata: object) -> set[str]:
        """Check direct edges, including redundant direct inputs such as Route -> Synth."""
        upstream = metadata.get("upstream") if isinstance(metadata, dict) else None
        if not isinstance(upstream, dict):
            raise InvalidPackage(f"Missing upstream metadata for {name}")
        validate_inputs(name, self.request.inputs[name], upstream.keys())
        for key, raw in upstream.items():
            ref = Ref(raw)
            if key == self.request.primary_stage:
                actual = self.request.primary
            elif key in history.stages:
                actual = stage_ref(history.stages[key])
            else:
                raise InvalidPackage(f"Missing {key} in published history for {name}")
            if ref not in (actual, actual.without_revision()):
                raise InvalidPackage(f"Published {name} expects {ref}, got {actual}")

        return set(upstream) - {self.request.primary_stage}

    def _expected(self, name: str, history: StagePins, metadata: object) -> set[str]:
        """Expand only the alternative branches used in this exact history."""
        if not self.request.inputs:
            return self.request.ancestors[name]
        needed = self._check_inputs(name, history, metadata)
        for stage in reversed(self.request.ancestors):
            if stage not in needed:
                continue
            for group in self.request.inputs[stage]:
                present = history.stages.keys() & set(group)
                if not present and self.request.primary_stage not in group:
                    raise InvalidPackage(f"Missing input for {stage}: expected one of {group}")
                needed.update(present)
        return needed

    def validate(self, name: str, history: StagePins, metadata: object) -> None:
        self.root.merge(history)
        expected = self._expected(name, history, metadata)
        if history.stages.keys() != expected:
            raise InvalidPackage(
                f"Published inputs for {name} disagree with the flow graph: "
                f"expected {sorted(expected)}, got {sorted(history.stages)}"
            )
        for key, binary in history.stages.items():
            if stage_ref(binary).package_name != self.request.packages.get(key):
                raise InvalidPackage(f"Unexpected package for {key}: {binary}")
