"""Published results of DFT insertion, scan Tcl and vector simulation."""

from vectra.api.runtime import Artifact, Interface


class DftRtlPackage(Interface):
    id = "stub.dft-rtl"
    version = "1.0"
    rtl = Artifact("dft-rtl")


class ScanTclPackage(Interface):
    id = "stub.scan-tcl"
    version = "1.0"
    scan_tcl = Artifact("scan-tcl")


class DftSimulationPackage(Interface):
    id = "stub.dft-simulation"
    version = "1.0"
    vectors = Artifact()
