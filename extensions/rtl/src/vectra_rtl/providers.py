"""Consumer-defined adapters and traversal policy for the runtime package graph."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

from vectra.api.errors import InvalidPackage
from vectra.api.package import Interface, Package

from ._internal.model import BuildContext, RtlInputs
from .filters import has_rtl_inputs

T = TypeVar("T", bound=Interface)


@dataclass(frozen=True)
class RtlSelection:
    """Local target and requests for children. Only the root sets compilation options."""

    name: str
    dependency_default: str
    dependency_targets: Mapping[str, str] = field(default_factory=dict)
    fixed_top: str | None = None
    auto_incdirs: bool | None = None
    single_unit: bool = True
    sort_packages: bool = True


class RtlProvider(Generic[T], ABC):
    """Read one interface. Providers are registered explicitly by the consuming flow."""

    interface: type[T]
    metadata_only = False

    def needs_checkout(self, model: T) -> bool:
        """Request Git only when the bound interface declares a source field."""
        return model.uses_sources

    def select_target(self, model: T, *, target: str, context: BuildContext) -> RtlSelection:  # noqa: ARG002
        """Forward the requested target unless the format has its own routing rules."""
        return RtlSelection(target, target)

    @abstractmethod
    def sources(self, model: T, *, target: str, context: BuildContext) -> RtlInputs:
        """Return local inputs for the selected target."""


# Each provider binds its own interface type, checked before any file access.
Providers = tuple[RtlProvider[Any], ...]


@dataclass(frozen=True, kw_only=True)
class RtlResolver:
    """Choose providers and filter dependency branches before downloading their files."""

    providers: Providers = ()
    choose: Callable[[Package, Providers, BuildContext], RtlProvider[Any]] | None = None
    select: Callable[[Package], bool] | None = None
    stop_at: Callable[[Package], bool] | None = None
    traverse_unknown: Callable[[Package], bool] | None = None
    blackboxes: Callable[[Package], tuple[str, ...]] | None = None

    def supports(self, package: Package) -> bool:
        return has_rtl_inputs(package) or any(
            package.has_interface(provider.interface) for provider in self.providers
        )

    def provider(self, package: Package, context: BuildContext) -> RtlProvider[Any] | None:
        """Prefer registered adapters and resolve ambiguity without probing file contents."""
        matches = tuple(p for p in self.providers if package.has_interface(p.interface))
        if len(matches) <= 1:
            return matches[0] if matches else None
        if self.choose is None:
            names = ", ".join(p.interface.id for p in matches)
            raise InvalidPackage(f"Multiple RTL providers for {package.ref}: {names}")
        selected = self.choose(package, matches, context)
        if not any(item is selected for item in matches):
            raise InvalidPackage(f"Selected RTL provider is not a candidate for {package.ref}")
        return selected


DEFAULT_RESOLVER = RtlResolver()
