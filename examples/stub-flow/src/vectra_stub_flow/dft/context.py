"""Typed inputs and source lists for DFT stages."""

from __future__ import annotations

from vectra.api.rtl import RtlPackage, SourceList

from ..runtime import ExtraInputs, StageContext


class DftContext(StageContext):
    """Provide the upstream packages used by a DFT stage."""

    def rtl_sources(self) -> SourceList:
        """Resolve the sources from the direct RTL input to insertion."""
        rtl = self.upstream_package(RtlPackage)
        return rtl.sources(self._catalog, exclude_macros=True)

    def insertion_inputs(self) -> ExtraInputs:
        """Summarize the RTL files used by the insertion stub."""
        return {"sources": [path.name for path in self.rtl_sources().files]}, ()
