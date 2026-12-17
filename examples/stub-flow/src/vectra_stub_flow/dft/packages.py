"""Published results of DFT insertion, scan Tcl and vector simulation."""

from pathlib import Path

from ..hard_macro import Stage
from ..packages import OutputKind, ToolPackage


class DftOutput(OutputKind):
    """File roles in the DFT results."""

    DFT_RTL = "dft-rtl"
    SCAN_TCL = "scan-tcl"
    VECTORS = "vectors"


class DftRtlPackage(ToolPackage):
    stage = Stage.DFT_RTL
    required_outputs = frozenset({DftOutput.DFT_RTL})

    @property
    def rtl(self) -> Path:
        return self._file(DftOutput.DFT_RTL)


class ScanTclPackage(ToolPackage):
    stage = Stage.SCAN_TCL
    required_outputs = frozenset({DftOutput.SCAN_TCL})

    @property
    def scan_tcl(self) -> Path:
        return self._file(DftOutput.SCAN_TCL)


class DftSimulationPackage(ToolPackage):
    stage = Stage.DFT_SIM
    required_outputs = frozenset({DftOutput.VECTORS})

    @property
    def vectors(self) -> Path:
        return self._file(DftOutput.VECTORS)
