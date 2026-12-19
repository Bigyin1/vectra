"""Physical inputs shared by stages that consume macro and technology views."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

from vectra.api.records import JSON
from vectra.api.runtime import RecipeContext

from ..be.packages import BackendResultPackage
from ..common.reports import input_summary
from .packages import CompiledMemoryPackage, PhysicalFiles, TechnologyLibrary
from .recipes import CompiledMemoryRecipe, TechnologyLibraryRecipe


@dataclass(frozen=True)
class PhysicalInputs:
    """The physical packages selected for one stage invocation."""

    context: RecipeContext

    @cached_property
    def macros(self) -> tuple[BackendResultPackage | CompiledMemoryPackage, ...]:
        """Read only macros at the current implementation boundary."""
        from ..be.stages import PnR

        memory = CompiledMemoryRecipe.definition
        layouts: list[BackendResultPackage | CompiledMemoryPackage] = []
        for component in self.context.components.topological(
            stop_at=lambda item: item.final_stage in (PnR, memory)
        ):
            if component.final_stage is PnR:
                layouts.append(component.result(PnR))
            elif component.primary_stage is memory:
                layouts.append(component.result(memory))
        return tuple(layouts)

    @cached_property
    def libraries(self) -> tuple[TechnologyLibrary, ...]:
        technology = TechnologyLibraryRecipe.definition
        return tuple(
            item.result(technology)
            for item in self.context.components.direct
            if item.primary_stage is technology
        )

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
            macros[macro.primary_ref.package_name] = input_summary(
                macro.ref, (view.macros[index].name for view in views)
            )
        return {"macros": macros}
