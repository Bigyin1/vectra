"""Prepare RTL tool invocations on a shared Conan graph."""

from __future__ import annotations

from dataclasses import dataclass, field

from vectra.api.catalog import Graph
from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.package import Package
from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Context
from vectra_rtl import BuildContext, RtlPackage, SourceList
from vectra_rtl.sources import _prepared_sources


@dataclass(frozen=True)
class RtlContext(Context):
    """Inputs available to every tool in a working RTL project."""

    build_context: BuildContext = field(default_factory=BuildContext)
    config: VectraConfig = field(default_factory=VectraConfig)

    def sources(
        self,
        module: str | None = None,
        *,
        target: str | None,
        exclude_macros: bool = False,
        readers: tuple[type[Package], ...] = (),
    ) -> SourceList:
        """Prepare the chosen target without resolving physical results."""
        graph = Graph.from_context(self)
        recipe = graph.loaded_recipe(self.ref)
        if not isinstance(recipe, PackageRecipe):
            raise InvalidPackage(f"Expected a working RTL recipe for {self.ref}")
        return _prepared_sources(
            graph,
            recipe,
            module,
            target,
            context=self.build_context,
            exclude_macros=exclude_macros,
            config=self.config,
            readers=readers,
        )


def dependency_sources(
    context: Context,
    rtl: RtlPackage,
    *,
    target: str,
    exclude_macros: bool = False,
    readers: tuple[type[Package], ...] = (),
) -> SourceList:
    """Resolve the direct RTL input on the tool's existing Conan graph."""
    return _prepared_sources(
        Graph.from_context(context).for_package(rtl),
        rtl,
        None,
        target,
        context=BuildContext(),
        config=None,
        readers=readers,
        exclude_macros=exclude_macros,
    )
