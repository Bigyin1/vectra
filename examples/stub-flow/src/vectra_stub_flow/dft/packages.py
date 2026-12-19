"""Published results of DFT insertion, scan Tcl and vector simulation."""

from vectra_rtl import RtlTarget, SourceList

from vectra.api.runtime import Artifact, Package, StageContext

from ..rtl.stages import SynthesizableRtl


class DftOutput:
    """File roles in the DFT results."""

    DFT_RTL = "dft-rtl"
    SCAN_TCL = "scan-tcl"
    VECTORS = "vectors"


class DftRtlPackage(Package, SynthesizableRtl):
    schema_version = "1.0"
    has_scan = True
    rtl = Artifact(DftOutput.DFT_RTL)

    def synthesis_sources(self, _context: StageContext) -> SourceList:
        return SourceList(files=(self.rtl,), target=RtlTarget.SYNTH)


class ScanTclPackage(Package):
    schema_version = "1.0"
    scan_tcl = Artifact(DftOutput.SCAN_TCL)


class DftSimulationPackage(Package):
    schema_version = "1.0"
    vectors = Artifact()
