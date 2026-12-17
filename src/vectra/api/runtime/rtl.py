"""Prepare RTL tool invocations on a shared component graph."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from ..config import VectraConfig
from ..errors import InvalidPackage
from ..recipes import RtlRecipe
from ..records import Record
from ..rtl import BuildContext, RtlTarget, SourceList
from ..rtl.sources import _prepared_sources
from .context import RecipeContext


@dataclass(frozen=True)
class RtlContext(RecipeContext):
    """Inputs available to every tool in a working RTL project."""

    primary: RtlRecipe
    build_context: BuildContext = field(default_factory=BuildContext)
    config: VectraConfig = field(default_factory=VectraConfig)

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
            graph=self._graph,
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
