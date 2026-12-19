"""Flow-owned component declarations, independent of individual releases."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..errors import InvalidPackage

if TYPE_CHECKING:
    from ..runtime import Stage


def _package_name(component: str, stage: str) -> str:
    return f"{component}-{stage}"


@dataclass(frozen=True, kw_only=True)
class Component:
    """Identify a component's endpoints and name its downstream Conan packages."""

    primary: Stage
    final: Stage | None = None
    package_name: Callable[[str, str], str] = _package_name

    def __post_init__(self) -> None:
        from ..runtime import Stage

        if not isinstance(self.primary, Stage):
            raise InvalidPackage("Declare a single Stage as primary")
        if self.final is None or self.final is self.primary:
            return
        if not isinstance(self.final, Stage):
            raise InvalidPackage("Declare a single Stage as final")
        if self.final.name == self.primary.name:
            raise InvalidPackage("A distinct final stage cannot reuse the primary name")
        if self.final._schema_version() is None:
            raise InvalidPackage("A downstream final stage requires a typed Package")
