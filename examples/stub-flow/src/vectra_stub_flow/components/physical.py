"""Physical inputs shared by stages that consume macro and technology views."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

from vectra.api.records import JSON
from vectra.api.runtime.context import RecipeContext

from ..be.packages import BackendResultPackage
from ..common.reports import input_summary
from .packages import CompiledMemoryPackage, PhysicalFiles, TechnologyLibrary


@dataclass(frozen=True)
class PhysicalInputs:
    """The physical packages selected for one stage invocation."""

    context: RecipeContext

    @cached_property
    def macros(self) -> tuple[BackendResultPackage | CompiledMemoryPackage, ...]:
        inputs = self.context.dependencies
        return (*inputs.all(BackendResultPackage), *inputs.all(CompiledMemoryPackage))

    @cached_property
    def libraries(self) -> tuple[TechnologyLibrary, ...]:
        return self.context.dependencies.all(TechnologyLibrary)

    @property
    def liberty(self) -> PhysicalFiles:
        return PhysicalFiles(
            tuple(macro.liberty for macro in self.macros),
            tuple(library.liberty for library in self.libraries),
        )

    @property
    def lef(self) -> PhysicalFiles:
        return PhysicalFiles(
            tuple(macro.lef for macro in self.macros),
            tuple(library.lef for library in self.libraries),
        )

    @property
    def gds(self) -> PhysicalFiles:
        return PhysicalFiles(
            tuple(macro.gds for macro in self.macros),
            tuple(library.gds for library in self.libraries),
        )

    def summary(self, *views: PhysicalFiles) -> dict[str, JSON]:
        """List only the macro files consumed by this tool."""
        macros: dict[str, JSON] = {}
        for index, macro in enumerate(self.macros):
            macros[macro.ref.package_name] = input_summary(
                macro.ref, (view.macros[index].name for view in views)
            )
        return {"macros": macros}
