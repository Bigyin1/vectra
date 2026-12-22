"""Flow-specific readers and traversal rules for the runtime dependency graph."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from vectra.api.errors import InvalidPackage
from vectra.api.package import Interface, Package

from ._internal.model import BuildContext, SourceList
from .filters import has_rtl_inputs


class RtlProvider(Protocol):
    """Adapt one external interface. Return only this package's local RTL inputs."""

    @property
    def interface(self) -> type[Interface]: ...

    def sources(self, package: Package, *, target: str, context: BuildContext) -> SourceList: ...


@dataclass(frozen=True, kw_only=True)
class RtlResolver:
    """Choose providers and filter dependency branches before downloading their files."""

    providers: tuple[RtlProvider, ...] = ()
    select: Callable[[Package], bool] | None = None
    stop_at: Callable[[Package], bool] | None = None
    blackboxes: Callable[[Package], tuple[str, ...]] | None = None

    def supports(self, package: Package) -> bool:
        return has_rtl_inputs(package) or any(
            package.has_interface(provider.interface) for provider in self.providers
        )

    def provider(self, package: Package) -> RtlProvider | None:
        """Explicit adapters override native reading. Reject ambiguous adapters."""
        matches = [p for p in self.providers if package.has_interface(p.interface)]
        if len(matches) > 1:
            names = ", ".join(p.interface.id for p in matches)
            raise InvalidPackage(f"Multiple RTL providers for {package.ref}: {names}")
        if not matches:
            return None
        provider = matches[0]
        package.interface(provider.interface)
        return provider


DEFAULT_RESOLVER = RtlResolver()
