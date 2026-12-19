"""Resolve component selections for a working or published primary."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

from ...api.errors import Conflict, InvalidPackage
from .component import ComponentStages
from .lock import LockedStages, StageLock, StagePins
from .resolver import StageResolver

if TYPE_CHECKING:
    from ...api.catalog import Catalog


@dataclass(frozen=True)
class StagePlan:
    """Use a local primary lock or the snapshot carried by a published primary."""

    components: Mapping[str, ComponentStages]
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
        lock = StageLock._load_if_present(self.path) if self.path is not None else self.snapshot
        if lock is None:
            return {}
        return self._entries(lock, exact=exact)

    def validate_snapshot(self, catalog: Catalog, snapshot: StageLock) -> None:
        """Check the exact snapshot being published without selecting any new versions."""
        entries = self._entries(snapshot, exact=True)
        for name, request in self.components.items():
            StageResolver(catalog, request).freeze(entries[name], update=False)

    def _entries(self, lock: StageLock, *, exact: bool) -> Mapping[str, LockedStages]:
        if self.components.keys() - lock.components.keys() or (
            exact and lock.components.keys() != self.components.keys()
        ):
            raise Conflict("Component set differs from components.lock. Run stage-lock --refresh")
        return lock.components

    @cached_property
    def _tool_entries(self) -> Mapping[str, LockedStages]:
        """Read one snapshot per context. Explicit lock operations always read the file."""
        return self.locked(exact=False)

    def request(self, name: str) -> ComponentStages:
        if name not in self.components:
            raise InvalidPackage(f"Declare results for {name} in the primary component_results")
        return self.components[name]

    def inherited_pins(self, catalog: Catalog, name: str) -> StagePins | None:
        """An inherited result can be read independently unless a snapshot governs the choice."""
        if name not in self.inherited or name in self._tool_entries:
            return None
        return StageResolver(catalog, self.request(name)).verify(self.inherited[name])

    def resolve_component(self, catalog: Catalog, name: str) -> StagePins:
        """Resolve only the component requested by a tool."""
        locked = self._tool_entries.get(name)
        inherited = self.inherited.get(name)
        if locked is not None and inherited is not None:
            fixed = locked.pins()
            if fixed != fixed.merge(inherited):
                raise Conflict(f"Upstream uses results outside components.lock for {name}")
        return StageResolver(catalog, self.request(name)).resolve(locked or inherited)

    def _refresh_component(self, catalog: Catalog, name: str) -> StageLock:
        """Reselect all requested results of one component, keeping its primary fixed."""
        if self.path is None or not self.path.exists():
            raise InvalidPackage("A component refresh requires an existing primary components.lock")
        if name not in self.components:
            raise InvalidPackage(f"Unknown component {name}")
        components = self.locked()
        resolver = StageResolver(catalog, self.components[name])
        selected = resolver.refresh(components[name])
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
        if self.path is None:
            raise InvalidPackage("Only a primary recipe can create components.lock")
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
