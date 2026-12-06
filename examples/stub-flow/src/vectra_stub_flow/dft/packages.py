"""Published results of DFT insertion, scan Tcl and vector simulation."""

from pathlib import Path

from ..packages import OutputKind, StageName, ToolPackage


class DftOutput(OutputKind):
    """File roles in the DFT results."""

    DFT_RTL = "dft-rtl"
    SCAN_TCL = "scan-tcl"
    VECTORS = "vectors"


class DftRtlPackage(ToolPackage):
    stage = StageName.DFT_RTL
    required_outputs = frozenset({DftOutput.DFT_RTL})
    team = stage.team
    artifact_type = stage.artifact_type

    @property
    def rtl(self) -> Path:
        return self._file(DftOutput.DFT_RTL)


class ScanTclPackage(ToolPackage):
    stage = StageName.SCAN_TCL
    required_outputs = frozenset({DftOutput.SCAN_TCL})
    team = stage.team
    artifact_type = stage.artifact_type

    @property
    def scan_tcl(self) -> Path:
        return self._file(DftOutput.SCAN_TCL)


class DftSimulationPackage(ToolPackage):
    stage = StageName.DFT_SIM
    required_outputs = frozenset({DftOutput.VECTORS})
    team = stage.team
    artifact_type = stage.artifact_type

    @property
    def vectors(self) -> Path:
        return self._file(DftOutput.VECTORS)
