"""RTL sources supplied to synthesis, with or without a generation step."""

from abc import ABC, abstractmethod

from vectra_rtl import RtlPackage, RtlTarget, SourceList
from vectra_rtl.context import RtlContext, primary_sources

from vectra.api.runtime import Stage, StageContext


class SynthesizableRtl(ABC):
    """The subset of RTL information required by the stub synthesizer."""

    has_scan = False

    @abstractmethod
    def synthesis_sources(self, context: StageContext) -> SourceList:
        """Return the complete input list for synthesis."""


class DesignRtlPackage(RtlPackage, SynthesizableRtl):
    def synthesis_sources(self, context: StageContext) -> SourceList:
        return primary_sources(context, target=RtlTarget.SYNTH, exclude_macros=True)


RTL = Stage(name="rtl", context=RtlContext, result=DesignRtlPackage)
