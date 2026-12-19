"""Published results of DFT insertion, scan Tcl and vector simulation."""

from vectra.api.runtime import Artifact, Package


class DftOutput:
    """File roles in the DFT results."""

    DFT_RTL = "dft-rtl"
    SCAN_TCL = "scan-tcl"
    VECTORS = "vectors"


class DftRtlPackage(Package):
    schema_version = "1.0"
    rtl = Artifact(DftOutput.DFT_RTL)


class ScanTclPackage(Package):
    schema_version = "1.0"
    scan_tcl = Artifact(DftOutput.SCAN_TCL)


class DftSimulationPackage(Package):
    schema_version = "1.0"
    vectors = Artifact()
