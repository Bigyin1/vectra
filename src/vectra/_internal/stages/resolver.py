"""Resolve compatible histories from published metadata, without installing artifacts."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import groupby
from typing import TYPE_CHECKING

from conan.tools.scm import Version  # type: ignore[import-untyped]

from ...api.errors import Conflict, InvalidPackage, NotFound
from ...api.records import Ref
from ..conan.registry import list_packages, require_binary
from ..packages.lookup import MissingRecipe, StoredPackage
from .component import ComponentStages
from .lock import LockedStages, StagePins, stage_ref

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
    """Select the requested results of one component and merge their histories."""

    def __init__(self, catalog: Catalog, request: ComponentStages) -> None:
        self.catalog = catalog
        self.request = request
        self.root = StagePins(
            primary=str(request.primary), package_id=request.package_id, stages={}
        )

    def _read(self, name: str, ref: Ref, *, pinned: str | None = None) -> StagePins:
        package = StoredPackage(self.catalog, ref)
        with _unique_release():
            recipe = package.recipe()
        record = recipe.record
        if record.primary_ref != self.request.primary:
            raise Conflict(
                f"{record.ref} belongs to {record.primary_ref}, expected {self.request.primary}"
            )
        if record.stage != name:
            raise InvalidPackage(f"{record.ref} is not a {name} result")
        if record._lineage is None:
            raise InvalidPackage(f"Missing stage lineage for {record.ref}")
        history = self.root.merge(record._lineage)
        with _unique_release():
            binary = pinned or package.binary(recipe)
        return history.with_stage(name, binary)

    def versions(self, stage: str) -> list[Ref]:
        package = self.request.packages[stage]
        entries = list_packages(self.catalog._client, f"{package}/*")
        refs = (Ref(key) for key in entries if key.startswith(f"{package}/") and "@" not in key)
        return sorted(refs, key=_version, reverse=True)

    def _candidate(self, stage: str, ref: Ref) -> tuple[Ref, StagePins | None, str]:
        try:
            return ref, self._read(stage, ref), ""
        except Conflict as error:
            log.debug("Skipping %s: %s", ref, error)
            return ref, None, str(error)

    def candidates(self, stage: str) -> Iterator[tuple[Ref, StagePins | None, str]]:
        """Inspect published histories for a single stage and primary configuration."""
        return (self._candidate(stage, ref) for ref in self.versions(stage))

    def _select(self, stage: str, version: str) -> StagePins | None:
        if version != "latest":
            ref = Ref(f"{self.request.packages[stage]}/{version}")
            try:
                return self._read(stage, ref)
            except MissingRecipe:
                return None
        for _, group in groupby(self.versions(stage), key=_version):
            choices = (self._candidate(stage, ref) for ref in group)
            matches = [choice for _, choice, _ in choices if choice is not None]
            if len(matches) > 1:
                versions = [item.stages[stage] for item in matches]
                raise Conflict(f"Specify an exact version of {stage}: {versions}")
            if matches:
                log.info("Selected %s", matches[0].stages[stage])
                return matches[0]
        return None

    def _verify(self, lock: StagePins | LockedStages) -> StagePins:
        pins = lock.pins() if isinstance(lock, LockedStages) else lock
        self.root.merge(pins)
        results = self.request.results
        # Only a saved snapshot enumerates pending requests. Inherited pins
        # can contain just the available subset of a producer's requests.
        expected = results.keys() | pins.stages.keys()
        if isinstance(lock, LockedStages) and lock.stages.keys() != expected:
            raise Conflict(
                f"Stage set changed for {lock.primary}. Expected {sorted(results)}. "
                f"Run stage-lock --refresh --component {self.request.primary.package_name}"
            )
        pins.check_versions(results)
        for locked_binary in pins.stages.values():
            require_binary(self.catalog._client, locked_binary)
        self._verify_history(pins)
        return pins

    def _verify_history(self, pins: StagePins) -> None:
        verified = self.root
        for name in self.request.results:
            if binary := pins.stages.get(name):
                ref = stage_ref(binary)
                if ref.package_name != self.request.packages[name]:
                    raise Conflict(f"Unexpected locked {name} package {ref}")
                verified = verified.merge(self._read(name, ref, pinned=binary))
        if verified != pins:
            raise Conflict(f"Incomplete or inconsistent locked history for {pins.primary}")

    def _select_missing(self, previous: StagePins) -> StagePins:
        pins = previous
        # Resolve each request independently, even if an earlier result also uses it.
        for stage, version in self.request.results.items():
            if stage not in previous.stages:
                choice = self._select(stage, version)
                if choice is not None:
                    pins = pins.merge(choice)
        pins.check_versions(self.request.results)
        return pins

    def resolve(
        self, lock: StagePins | LockedStages | None = None, *, partial: bool = False
    ) -> StagePins:
        pins = self._verify(lock) if lock is not None else self._select_missing(self.root)
        if not partial:
            for stage in self.request.results.keys() - pins.stages.keys():
                if isinstance(lock, LockedStages):
                    lock.require(stage)
                raise NotFound(
                    f"No compatible {stage} for {self.request.primary} "
                    f"(package ID {self.request.package_id})"
                )
        return pins

    def refresh(self, previous: LockedStages) -> LockedStages:
        """Keep the primary configuration and require a completed replacement."""
        self.root.merge(previous.pins())
        selected = self.freeze(None, update=False)
        for stage, binary in selected.stages.items():
            if binary is None:
                name = self.request.primary.package_name
                raise InvalidPackage(f"No compatible {stage} for {name}. Lock unchanged")
        return selected

    def freeze(self, locked: LockedStages | None, *, update: bool) -> LockedStages:
        previous = self._verify(locked) if locked is not None else self.root
        if locked is not None and not update:
            return locked
        pins = self._select_missing(previous)
        for name in pins.stages.keys() - previous.stages.keys():
            require_binary(self.catalog._client, pins.stages[name])
        stages: dict[str, str | None] = dict.fromkeys(self.request.results)
        stages.update(pins.stages)
        return LockedStages(primary=pins.primary, package_id=pins.package_id, stages=stages)
