"""Prepare RTL tool invocations on a shared Conan graph."""

from __future__ import annotations

from dataclasses import dataclass, field

from vectra.api.config import VectraConfig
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
