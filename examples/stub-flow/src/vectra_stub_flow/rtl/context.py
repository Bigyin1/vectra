"""Project operations shared by RTL publication and developer checks."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from vectra.api.catalog import Catalog
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Record
from vectra.api.rtl import RtlMetadata, SourceList, macro_artifacts, source_list, testbench_sources

from ..be.packages import BackendResultPackage
from ..packages import ArtifactType


@dataclass(frozen=True)
class RtlContext:
    """Bind the working RTL recipe to the Conan catalog for one invocation."""

    _catalog: Catalog
    _recipe: RtlRecipe

    @property
    def metadata(self) -> RtlMetadata | None:
        """Return the release kind, default top module and targets."""
        return self._recipe.rtl

    def sources(
        self,
        module: str | None = None,
        *,
        targets: Iterable[str] | None = None,
        exclude_macros: bool = False,
    ) -> SourceList:
        """Resolve sources for a module or the top declared in the recipe."""
        return source_list(
            self._catalog, self._recipe, module, targets=targets, exclude_macros=exclude_macros
        )

    def testbench_sources(
        self, module: str | None = None, *, targets: Iterable[str] | None = None
    ) -> dict[str, SourceList]:
        """Resolve separate source lists for one or all declared testbenches."""
        return testbench_sources(self._catalog, self._recipe, module, targets=targets)

    def macro_layouts(self, sources: SourceList) -> tuple[BackendResultPackage, ...]:
        """Fetch typed layout packages for the macros in a resolved source list."""
        records = macro_artifacts(self._catalog, sources, ArtifactType.BACKEND_RESULT.value)
        return tuple(BackendResultPackage(record) for record in records)

    def publish(self) -> Record:
        """Publish the checkout as the RTL package declared by the recipe."""
        return self._recipe.publish(self._catalog)
