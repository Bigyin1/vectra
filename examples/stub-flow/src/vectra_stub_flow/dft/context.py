"""Typed inputs and source lists for DFT stages."""

from __future__ import annotations

from functools import cached_property

from vectra.api.rtl import RtlPackage, SourceList

from ..packages import StageName
from ..runtime import ExtraInputs, StageContext


class DftContext(StageContext):
    """Provide the upstream packages used by a DFT stage."""

    @cached_property
    def rtl_sources(self) -> SourceList:
        """Resolve the sources from the direct RTL input to insertion."""
        rtl = self.upstream_package(RtlPackage)
        return rtl.sources(self._catalog, exclude_macros=True)

    def prepare(self) -> ExtraInputs:
        """Provide RTL sources for insertion from the declared upstream package."""
        if self.stage is not StageName.DFT_RTL:
            return super().prepare()
        return {"sources": [path.name for path in self.rtl_sources.files]}, ()
