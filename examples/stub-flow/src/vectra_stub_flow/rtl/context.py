"""Project operations shared by RTL publication and developer checks."""

from __future__ import annotations

from dataclasses import dataclass

from vectra.api.catalog import Catalog
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Record
from vectra.api.rtl import SourceList, source_list, testbench_sources

from ..be.packages import MacroLayout, macro_layouts
from ..component_recipes import PhysicalComponentRecipe


@dataclass(frozen=True)
class RtlContext:
    """Bind the working RTL recipe to the Conan catalog for one invocation."""

    _catalog: Catalog
    _recipe: RtlRecipe

    def sources(
        self,
        module: str | None = None,
        *,
        target: str | None = None,
        exclude_macros: bool = False,
    ) -> SourceList:
        """Prepare RTL files and optional top names for the tool."""
        return source_list(
            self._catalog, self._recipe, module, target=target, exclude_macros=exclude_macros
        )

    def testbench_sources(
        self, module: str | None = None, *, target: str | None = None
    ) -> dict[str, SourceList]:
        """Resolve separate source lists for one or all declared testbenches."""
        return testbench_sources(self._catalog, self._recipe, module, target=target)

    def macro_layouts(self, sources: SourceList) -> tuple[MacroLayout, ...]:
        """Fetch typed layout packages for the macros in a resolved source list."""
        return macro_layouts(self._catalog, sources.macros)

    def publish(self) -> Record:
        """Publish the primary package with its selected dependencies."""
        recipe = self._recipe
        kind = self._recipe.component_kind
        if kind is not None and kind.is_macro:
            self.sources()
        external = (
            recipe.external_names if isinstance(recipe, PhysicalComponentRecipe) else frozenset()
        )
        return recipe.publish(self._catalog, external_names=external)
