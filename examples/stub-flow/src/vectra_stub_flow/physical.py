"""Physical inputs shared by stages that consume macro and technology views."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from vectra.api.records import JSON
from vectra.api.rtl import RtlPackage
from vectra.api.runtime import StageContext, StagePackage
from vectra.api.stages import StagePins

from .be.packages import MacroLayout, macro_layouts
from .packages import TechnologyLibrary, input_summary
from .selection import macro_plan


@dataclass(frozen=True)
class PhysicalFiles:
    """One view across the selected macros and technology libraries."""

    macros: tuple[Path, ...]
    libraries: tuple[Path, ...]


@dataclass(frozen=True)
class PhysicalInputs:
    """The physical packages selected for one stage invocation."""

    selected_stages: Mapping[str, StagePins]
    macros: tuple[MacroLayout, ...]
    libraries: tuple[TechnologyLibrary, ...]

    @classmethod
    def resolve(cls, context: StageContext) -> PhysicalInputs:
        """Keep implementation choices inherited from all upstream stages."""
        catalog = context.catalog
        owner = catalog.info(context.primary_ref)
        macros, libraries = RtlPackage(owner).physical_dependencies(
            catalog, lockfile=context.lockfile
        )
        selected = macro_plan(macros, owner, context.inherited_stages).resolve(catalog)
        return cls(
            selected,
            macro_layouts(catalog, macros, selected),
            tuple(map(TechnologyLibrary, libraries)),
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
            primary = macro.primary_ref if isinstance(macro, StagePackage) else macro.ref
            macros[primary.package_name] = input_summary(
                macro.ref, (view.macros[index].name for view in views)
            )
        return {"macros": macros}
