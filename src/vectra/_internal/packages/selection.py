"""Resolve compatible histories from published metadata, without installing artifacts."""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from functools import cached_property
from itertools import groupby
from typing import TYPE_CHECKING

from conan.tools.scm import Version  # type: ignore[import-untyped]

from ...api.errors import Conflict, InvalidPackage, NotFound
from ...api.records import Ref
from ...api.stages import StagePins, StageRequest, merge_pins, stage_ref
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

    def __init__(self, catalog: Catalog, request: StageRequest) -> None:
        self.catalog = catalog
        self.request = request
        self.stage = request.requested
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
            raise Conflict(f"Missing stage lineage for {ref}")
        if record.primary_ref != self.request.primary:
            raise Conflict(
                f"{ref} belongs to {record.primary_ref}, expected {self.request.primary}"
            )
        if isinstance(record.payload, Mapping) and record.payload.get("stage", name) != name:
            raise InvalidPackage(f"{ref} is not a {name} result")
        self._check_history(history)
        with _unique_release():
            binary = pinned or package.binary(recipe)
        result = history.model_copy(update={"stages": merge_pins(history.stages, {name: binary})})
        self._cache[ref] = result
        self._cache[record.ref] = result
        return result

    def _check_history(self, history: StagePins) -> None:
        self.root.merge(history)
        for key, binary in history.stages.items():
            if stage_ref(binary).package_name != self.request.packages.get(key):
                raise Conflict(f"Unexpected package for {key}: {binary}")

    @cached_property
    def _constraints(self) -> StagePins:
        pins = self.root
        for name, version in self.request.constraints.items():
            ref = Ref(f"{self.request.packages[name]}/{version}")
            pins = pins.merge(self._read(name, ref))
        return pins

    def _locked(self, lock: StagePins) -> StagePins:
        self.root.merge(lock)
        self._validate_constraints(lock)
        verified = self.root
        for name in dict.fromkeys([self.stage, *lock.stages]):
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

    def _validate_constraints(self, lock: StagePins) -> None:
        for name, version in self.request.constraints.items():
            if name not in lock.stages or stage_ref(lock.stages[name]).version != version:
                raise Conflict(
                    f"Locked selection for {self.request.primary} conflicts with {name}/{version}"
                )
        if self.stage not in lock.stages:
            raise Conflict(f"Missing locked stage {self.stage} for {self.request.primary}")

    @cached_property
    def versions(self) -> list[Ref]:
        package = self.request.packages[self.stage]
        # Fetch revisions only for versions we actually examine.
        entries = list_packages(self.catalog._client, f"{package}/*")
        refs = (Ref(key) for key in entries if key.startswith(f"{package}/") and "@" not in key)
        return sorted(refs, key=_version, reverse=True)

    def _candidate(self, ref: Ref) -> tuple[Ref, StagePins | None, str]:
        try:
            choice = self._constraints.merge(self._read(self.stage, ref))
        except (Conflict, NotFound) as error:
            log.debug("Skipping %s: %s", ref, error)
            return ref, None, str(error)
        return ref, choice, ""

    def candidates(self) -> Iterator[tuple[Ref, StagePins | None, str]]:
        """Yield compatible histories and an explanation for each rejected version."""
        return map(self._candidate, self.versions)

    def resolve(self, lock: StagePins | None) -> StagePins:
        if lock is not None:
            return self._locked(lock)
        pins = self._constraints
        if self.stage in pins.stages:
            return pins
        for _, group in groupby(self.versions, key=_version):
            matches = [
                candidate
                for _, candidate, _ in map(self._candidate, group)
                if candidate is not None
            ]
            if len(matches) > 1:
                versions = [item.stages[self.stage] for item in matches]
                raise Conflict(f"Specify an exact version of {self.stage}: {versions}")
            if matches:
                log.info("Selected %s", matches[0].stages[self.stage])
                return matches[0]
        raise NotFound(
            f"No compatible {self.stage} for {self.request.primary} "
            f"(package ID {self.request.package_id}, constraints {dict(self.request.constraints)})"
        )
