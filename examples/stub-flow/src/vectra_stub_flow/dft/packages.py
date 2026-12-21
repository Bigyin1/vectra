"""Published results of DFT insertion, scan Tcl and vector simulation."""

from vectra.api.runtime import Artifact, Package


class DftRtlPackage(Package):
    schema_id = "stub.dft-rtl"
    schema_version = "1.0"
    rtl = Artifact("dft-rtl")


class ScanTclPackage(Package):
    schema_id = "stub.scan-tcl"
    schema_version = "1.0"
    scan_tcl = Artifact("scan-tcl")


class DftSimulationPackage(Package):
    schema_id = "stub.dft-simulation"
    schema_version = "1.0"
    vectors = Artifact()
