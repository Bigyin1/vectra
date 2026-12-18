"""Published results of DFT insertion, scan Tcl and vector simulation."""

from pathlib import Path

from vectra.api.runtime import OutputKind, StagePackage

from ..hard_macro.stages import Stage


class DftOutput(OutputKind):
    """File roles in the DFT results."""

    DFT_RTL = "dft-rtl"
    SCAN_TCL = "scan-tcl"
    VECTORS = "vectors"


class DftRtlPackage(StagePackage):
    schema_version = "1.0"
    stage = Stage.DFT_RTL
    required_outputs = frozenset({DftOutput.DFT_RTL})

    @property
    def rtl(self) -> Path:
        return self.file(DftOutput.DFT_RTL)


class ScanTclPackage(StagePackage):
    schema_version = "1.0"
    stage = Stage.SCAN_TCL
    required_outputs = frozenset({DftOutput.SCAN_TCL})

    @property
    def scan_tcl(self) -> Path:
        return self.file(DftOutput.SCAN_TCL)


class DftSimulationPackage(StagePackage):
    schema_version = "1.0"
    stage = Stage.DFT_SIM
    required_outputs = frozenset({DftOutput.VECTORS})

    @property
    def vectors(self) -> Path:
        return self.file(DftOutput.VECTORS)
