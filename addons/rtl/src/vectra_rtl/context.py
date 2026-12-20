"""Prepare RTL tool invocations on a shared Conan graph."""

from __future__ import annotations

from dataclasses import dataclass, field

from vectra.api.config import VectraConfig
from vectra.api.runtime import StageContext
from vectra_rtl import BuildContext, RtlPackage, SourceList
from vectra_rtl.sources import _prepared_sources


@dataclass(frozen=True)
class RtlContext(StageContext):
    """Inputs available to every tool in a working RTL project."""

    build_context: BuildContext = field(default_factory=BuildContext)
    config: VectraConfig = field(default_factory=VectraConfig)

    def sources(
        self, module: str | None = None, *, target: str | None, exclude_macros: bool = False
    ) -> SourceList:
        """Prepare the chosen target without resolving physical results."""
        return _prepared_sources(
            self.catalog,
            self.recipe,
            module,
            target,
            context=self.build_context,
            exclude_macros=exclude_macros,
            config=self.config,
            graph=self.graph,
        )


def dependency_sources(
    context: StageContext, rtl: RtlPackage, *, target: str, exclude_macros: bool = False
) -> SourceList:
    """Resolve the direct RTL input on the tool's existing Conan graph."""
    return _prepared_sources(
        context.catalog,
        rtl.ref,
        None,
        target,
        context=BuildContext(),
        config=None,
        exclude_macros=exclude_macros,
        graph=context.graph.for_package(rtl.ref),
    )
