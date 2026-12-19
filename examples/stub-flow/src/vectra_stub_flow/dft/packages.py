"""Published results of DFT insertion, scan Tcl and vector simulation."""

from pathlib import Path

from vectra.api.rtl import RtlTarget, SourceList
from vectra.api.runtime import OutputKind, StageContext, StagePackage

from ..rtl.stages import SynthesizableRtl


class DftOutput(OutputKind):
    """File roles in the DFT results."""

    DFT_RTL = "dft-rtl"
    SCAN_TCL = "scan-tcl"
    VECTORS = "vectors"


class DftRtlPackage(StagePackage, SynthesizableRtl):
    schema_version = "1.0"
    has_scan = True
    required_outputs = frozenset({DftOutput.DFT_RTL})

    def synthesis_sources(self, _context: StageContext) -> SourceList:
        return SourceList(files=(self.rtl,), target=RtlTarget.SYNTH)

    @property
    def rtl(self) -> Path:
        return self.file(DftOutput.DFT_RTL)


class ScanTclPackage(StagePackage):
    schema_version = "1.0"
    required_outputs = frozenset({DftOutput.SCAN_TCL})

    @property
    def scan_tcl(self) -> Path:
        return self.file(DftOutput.SCAN_TCL)


class DftSimulationPackage(StagePackage):
    schema_version = "1.0"
    required_outputs = frozenset({DftOutput.VECTORS})

    @property
    def vectors(self) -> Path:
        return self.file(DftOutput.VECTORS)
