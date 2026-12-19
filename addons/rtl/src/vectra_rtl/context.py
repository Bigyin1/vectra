"""Prepare RTL tool invocations on a shared component graph."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.runtime import StageContext
from vectra_rtl import BuildContext, RtlTarget, SourceList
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
            self.recipe if self.is_primary else self.primary_ref,
            module,
            target,
            context=self.build_context,
            exclude_macros=exclude_macros,
            config=self.config,
            graph=self.graph,
        )

    def testbench_sources(
        self, module: str | None = None, *, target: str = RtlTarget.SIM
    ) -> dict[str, SourceList]:
        """Select one or all local testbenches."""
        if target is None:
            raise InvalidPackage("Testbench target cannot be None. Omit target to use 'sim'.")
        inputs = self.sources(module, target=target)
        if not inputs.tops:
            raise InvalidPackage(f"Select a testbench top for {self.primary_ref}")
        return {name: replace(inputs, tops=(name,)) for name in inputs.tops}


def primary_sources(
    context: StageContext, *, target: str, exclude_macros: bool = False
) -> SourceList:
    """Resolve the direct RTL input on the tool's existing component graph."""
    primary = context.recipe.component_type.primary
    rtl = context.upstream.get(primary)
    if rtl is None:
        raise InvalidPackage(f"Expected a direct upstream input from {primary.name!r}")
    return _prepared_sources(
        context.catalog,
        rtl.ref,
        None,
        target,
        context=BuildContext(),
        config=None,
        exclude_macros=exclude_macros,
        graph=context.graph,
    )
