"""Prepare RTL tool invocations on a shared component graph."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from vectra.api.errors import InvalidPackage
from vectra.api.runtime import StageContext
from vectra_rtl.config import RtlConfig

from .packages import RtlPackage

if TYPE_CHECKING:
    from vectra_rtl.recipes import RtlRecipe
from vectra.api.records import Record
from vectra.api.runtime import RecipeContext
from vectra_rtl import BuildContext, RtlTarget, SourceList
from vectra_rtl.sources import _prepared_sources


@dataclass(frozen=True)
class RtlContext(RecipeContext):
    """Inputs available to every tool in a working RTL project."""

    primary: RtlRecipe
    build_context: BuildContext = field(default_factory=BuildContext)
    config: RtlConfig = field(default_factory=RtlConfig)

    def sources(
        self, module: str | None = None, *, target: str | None, exclude_macros: bool = False
    ) -> SourceList:
        """Prepare the chosen target without resolving physical results."""
        return _prepared_sources(
            self.catalog,
            self.primary,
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
            raise InvalidPackage(f"Select a testbench top for {self.primary._package_ref}")
        return {name: replace(inputs, tops=(name,)) for name in inputs.tops}

    def publish(self) -> Record:
        """Publish the primary without running tools."""
        return self.primary.publish(self.catalog)


def primary_sources(
    context: StageContext, *, target: str, exclude_macros: bool = False
) -> SourceList:
    """Resolve the direct RTL input on the tool's existing component graph."""
    rtl = context.upstream.one(RtlPackage)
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
