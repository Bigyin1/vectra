"""Resolve component selections for a working or published primary."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from ..errors import Conflict, InvalidPackage
from .component import MultiStageComponent
from .lock import LockedStages, StageLock, StagePins

if TYPE_CHECKING:
    from ..catalog import Catalog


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
        from ..._internal.packages.selection import StageResolver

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
        from ..._internal.packages.selection import StageResolver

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
