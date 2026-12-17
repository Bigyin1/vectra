"""Physical inputs shared by stages that consume macro and technology views."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from vectra.api.records import JSON
from vectra.api.runtime import RecipeContext, StageContext, StagePackage

from .be.packages import BackendResultPackage, MacroLayout
from .packages import CompiledMemoryPackage, TechnologyLibrary, input_summary


def macro_layouts(context: RecipeContext) -> tuple[MacroLayout, ...]:
    return context.dependencies(BackendResultPackage, CompiledMemoryPackage)


@dataclass(frozen=True)
class PhysicalFiles:
    """One view across the selected macros and technology libraries."""

    macros: tuple[Path, ...]
    libraries: tuple[Path, ...]


@dataclass(frozen=True)
class PhysicalInputs:
    """The physical packages selected for one stage invocation."""

    macros: tuple[MacroLayout, ...]
    libraries: tuple[TechnologyLibrary, ...]

    @classmethod
    def resolve(cls, context: StageContext) -> PhysicalInputs:
        """Keep implementation choices inherited from all upstream stages."""
        return cls(macro_layouts(context), context.dependencies(TechnologyLibrary))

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
            primary = macro.primary_ref if isinstance(macro, StagePackage) else macro.ref
            macros[primary.package_name] = input_summary(
                macro.ref, (view.macros[index].name for view in views)
            )
        return {"macros": macros}
