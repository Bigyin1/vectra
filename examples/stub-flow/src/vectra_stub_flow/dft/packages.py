"""Published results of DFT insertion, scan Tcl and vector simulation."""

from vectra.api.runtime import Artifact, Package


class DftRtlPackage(Package):
    schema_version = "1.0"
    rtl = Artifact("dft-rtl")


class ScanTclPackage(Package):
    schema_version = "1.0"
    scan_tcl = Artifact("scan-tcl")


class DftSimulationPackage(Package):
    schema_version = "1.0"
    vectors = Artifact()
