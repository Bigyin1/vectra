"""Prepare RTL tool invocations on a shared Conan graph."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from typing import ClassVar

from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.runtime import Context, Package
from vectra_rtl import BuildContext, SourceList
from vectra_rtl.providers import DEFAULT_RESOLVER, RtlResolver
from vectra_rtl.sources import _prepared_sources


@dataclass(frozen=True)
class RtlContext(Context):
    """Inputs available to every tool in a working RTL project."""

    build_context: BuildContext = field(default_factory=BuildContext)
    config: VectraConfig = field(default_factory=VectraConfig)

    def sources(
        self,
        module: str | None = None,
        *,
        target: str | None,
        resolver: RtlResolver = DEFAULT_RESOLVER,
    ) -> SourceList:
        """Prepare the chosen target without resolving physical results."""
        return _prepared_sources(
            self,
            None,
            module,
            target,
            context=self.build_context,
            resolver=resolver,
            config=self.config,
        )


def dependency_sources(
    context: Context,
    rtl: Package | None,
    *,
    target: str | None,
    resolver: RtlResolver = DEFAULT_RESOLVER,
) -> SourceList:
    """Resolve the direct RTL input on the tool's existing Conan graph."""
    return _prepared_sources(
        context,
        rtl,
        None,
        target,
        context=BuildContext(),
        config=None,
        resolver=resolver,
    )


class RtlInputContext(Context):
    """Use one direct build input as the design for an RTL-consuming tool."""

    design_group: ClassVar[str] = "design"
    rtl_target: ClassVar[str] = "synth"

    @property
    def resolver(self) -> RtlResolver:
        """The flow can select a policy using the declared design input."""
        return DEFAULT_RESOLVER

    @cached_property
    def design(self) -> Package:
        """Keep the input's declared reader when selecting the design."""
        inputs = self.build_inputs.group(self.design_group)
        if len(inputs) != 1:
            names = ", ".join(inputs) or "none"
            raise InvalidPackage(
                f"{self.ref} requires exactly one input in {self.design_group!r}, got {names}"
            )
        return inputs.direct()[0]

    def validate_inputs(self) -> None:
        if not self.resolver.supports(self.design):
            raise InvalidPackage(f"No RTL provider for {self.design.ref} in {self.design_group!r}")

    @cached_property
    def rtl_sources(self) -> SourceList:
        """Prepare the design once, sharing the tool invocation's Conan graph."""
        return dependency_sources(self, self.design, target=self.rtl_target, resolver=self.resolver)
