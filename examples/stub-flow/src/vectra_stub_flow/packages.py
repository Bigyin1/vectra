"""Typed inputs and results for the example flow's published packages."""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from pathlib import Path
from typing import ClassVar

from vectra.api.errors import InvalidPackage
from vectra.api.records import Record, Ref


class Team(str, Enum):
    RTL = "rtl"
    DFT = "dft"
    BE = "be"


class ArtifactType(str, Enum):
    DFT_RTL = "output"
    NETLIST = "netlist"
    SCAN_TCL = "scan"
    BACKEND_RESULT = "result"
    VECTORS = "vectors"


class OutputKind(str, Enum):
    """Logical file roles within stage results."""

    DFT_RTL = "dft-rtl"
    NETLIST = "netlist"
    SCAN_TCL = "scan-tcl"
    GDS = "gds"
    LIBERTY = "liberty"
    LEF = "lef"
    ROUTED_NETLIST = "routed-netlist"
    ATPG_SIMULATION_DATA = "atpg-simulation-data"
    VECTORS = "vectors"


class StageName(str, Enum):
    """Stage identifiers with the corresponding Conan package coordinates."""

    RTL = ("rtl", Team.RTL, None)
    DFT_RTL = ("dft-rtl", Team.DFT, ArtifactType.DFT_RTL)
    SYNTH = ("synth", Team.BE, ArtifactType.NETLIST)
    SCAN_TCL = ("scan-tcl", Team.DFT, ArtifactType.SCAN_TCL)
    ROUTE = ("route", Team.BE, ArtifactType.BACKEND_RESULT)
    DFT_SIM = ("dft-sim", Team.DFT, ArtifactType.VECTORS)

    team: Team
    artifact_type: ArtifactType | None

    def __new__(cls, name: str, team: Team, artifact_type: ArtifactType | None) -> StageName:
        member = str.__new__(cls, name)
        member._value_ = name
        member.team = team
        member.artifact_type = artifact_type
        return member

    def ref(self, namespace: str, component: str, *, version: str) -> Ref:
        """Reference this stage's package for the specified component release."""
        if self.artifact_type is None:
            return Ref.from_fields(namespace, component, version=version)
        return Ref.from_fields(
            namespace, component, self.team.value, self.artifact_type.value, version
        )


class ToolPackage:
    """A tool stage result with typed access to its published files."""

    stage: ClassVar[StageName]
    team: ClassVar[Team]
    artifact_type: ClassVar[ArtifactType | None]
    external_outputs: ClassVar[frozenset[OutputKind]] = frozenset()

    def __init__(self, record: Record) -> None:
        payload = record.payload
        if not isinstance(payload, Mapping) or payload.get("stage") != self.stage.value:
            raise InvalidPackage(f"{record.ref} is not a result of stage {self.stage.value!r}")
        anchor = payload.get("rtl_anchor")
        if not isinstance(anchor, str):
            raise InvalidPackage(f"{record.ref} is missing the RTL reference")
        self._record = record
        self.rtl_ref = Ref(anchor)
        outputs = payload.get("outputs", {})
        if not isinstance(outputs, Mapping):
            raise InvalidPackage(f"{record.ref} has invalid output metadata")
        self._outputs = outputs

    @property
    def ref(self) -> Ref:
        return self._record.ref

    @property
    def files(self) -> Mapping[str, Path]:
        return self._record.files

    def _file(self, kind: OutputKind) -> Path:
        name = self._outputs.get(kind.value)
        if isinstance(name, str):
            path = self.files.get(name)
            if path is not None:
                return path
        raise InvalidPackage(f"Package {self.ref} does not provide {kind.value}")


class DftRtlPackage(ToolPackage):
    stage = StageName.DFT_RTL
    team = stage.team
    artifact_type = stage.artifact_type

    @property
    def rtl(self) -> Path:
        return self._file(OutputKind.DFT_RTL)


class NetlistPackage(ToolPackage):
    stage = StageName.SYNTH
    team = stage.team
    artifact_type = stage.artifact_type

    @property
    def netlist(self) -> Path:
        return self._file(OutputKind.NETLIST)


class ScanTclPackage(ToolPackage):
    stage = StageName.SCAN_TCL
    team = stage.team
    artifact_type = stage.artifact_type

    @property
    def scan_tcl(self) -> Path:
        return self._file(OutputKind.SCAN_TCL)


class BackendResultPackage(ToolPackage):
    stage = StageName.ROUTE
    team = stage.team
    artifact_type = stage.artifact_type

    @property
    def gds(self) -> Path:
        return self._file(OutputKind.GDS)

    @property
    def liberty(self) -> Path:
        return self._file(OutputKind.LIBERTY)

    @property
    def lef(self) -> Path:
        return self._file(OutputKind.LEF)

    @property
    def routed_netlist(self) -> Path:
        return self._file(OutputKind.ROUTED_NETLIST)

    @property
    def atpg_simulation_data(self) -> Path:
        """Backend handoff data for ATPG vector simulation."""
        return self._file(OutputKind.ATPG_SIMULATION_DATA)


class DftSimulationPackage(ToolPackage):
    stage = StageName.DFT_SIM
    team = stage.team
    artifact_type = stage.artifact_type

    @property
    def vectors(self) -> Path:
        return self._file(OutputKind.VECTORS)
