"""Project operations shared by RTL publication and developer checks."""

from __future__ import annotations

from dataclasses import dataclass, field

from vectra.api.catalog import Catalog
from vectra.api.config import VectraConfig
from vectra.api.recipes import RtlRecipe
from vectra.api.records import ComponentKind, Record
from vectra.api.rtl import BuildContext, RtlTarget, SourceList, source_list, testbench_sources

from ..be.packages import MacroLayout, macro_layouts
from ..component_recipes import PhysicalComponentRecipe


@dataclass(frozen=True)
class RtlContext:
    """Bind the working RTL recipe to the Conan catalog for one invocation."""

    _catalog: Catalog
    _recipe: RtlRecipe
    _build_context: BuildContext = field(default_factory=BuildContext)
    _config: VectraConfig = field(default_factory=VectraConfig)

    def sources(
        self,
        module: str | None = None,
        *,
        target: str | None,
        exclude_macros: bool = False,
    ) -> SourceList:
        """Prepare RTL files and optional top names for the tool."""
        return source_list(
            self._catalog,
            self._recipe,
            module,
            target=target,
            context=self._build_context,
            exclude_macros=exclude_macros,
            config=self._config,
        )

    def testbench_sources(
        self, module: str | None = None, *, target: str = RtlTarget.SIM
    ) -> dict[str, SourceList]:
        """Resolve a source list for each selected local testbench."""
        return testbench_sources(
            self._catalog,
            self._recipe,
            module,
            target=target,
            context=self._build_context,
            config=self._config,
        )

    def macro_layouts(self, sources: SourceList) -> tuple[MacroLayout, ...]:
        """Fetch typed layout packages for the macros in a resolved source list."""
        return macro_layouts(self._catalog, sources.macros)

    def publish(self) -> Record:
        """Publish the primary package with its selected dependencies."""
        recipe = self._recipe
        kind = recipe.component_kind
        target = None
        if kind is not None and kind.is_macro:
            target = RtlTarget.SYNTH
        elif kind is ComponentKind.SOFT_IP and recipe.track_sources:
            target = RtlTarget.DEFAULT
        if target is not None:
            source_list(self._catalog, recipe, target=target, context=self._build_context)
        external = (
            recipe.external_names if isinstance(recipe, PhysicalComponentRecipe) else frozenset()
        )
        return recipe.publish(self._catalog, external_names=external)
