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
    outputs: ClassVar[tuple[str, ...]]

    def __init__(self, record: Record) -> None:
        payload = record.payload
        if not isinstance(payload, Mapping) or payload.get("stage") != self.stage.value:
            raise InvalidPackage(f"{record.ref} is not a result of stage {self.stage.value!r}")
        anchor = payload.get("rtl_anchor")
        if not isinstance(anchor, str):
            raise InvalidPackage(f"{record.ref} is missing the RTL reference")
        self._record = record
        self.rtl_ref = Ref(anchor)

    @property
    def ref(self) -> Ref:
        return self._record.ref

    @property
    def files(self) -> Mapping[str, Path]:
        return self._record.files

    def _file(self, name: str) -> Path:
        try:
            return self.files[name]
        except KeyError as error:
            raise InvalidPackage(f"Package {self.ref} does not provide {name}") from error

    @classmethod
    def output_names(cls, component: str) -> tuple[str, ...]:
        return tuple(name.format(component=component) for name in cls.outputs)


class DftRtlPackage(ToolPackage):
    stage = StageName.DFT_RTL
    team = stage.team
    artifact_type = stage.artifact_type
    outputs = ("dft.sv",)

    @property
    def rtl(self) -> Path:
        return self._file("dft.sv")


class NetlistPackage(ToolPackage):
    stage = StageName.SYNTH
    team = stage.team
    artifact_type = stage.artifact_type
    outputs = ("netlist.v",)

    @property
    def netlist(self) -> Path:
        return self._file("netlist.v")


class ScanTclPackage(ToolPackage):
    stage = StageName.SCAN_TCL
    team = stage.team
    artifact_type = stage.artifact_type
    outputs = ("scan.tcl",)

    @property
    def scan_tcl(self) -> Path:
        return self._file("scan.tcl")


class BackendResultPackage(ToolPackage):
    stage = StageName.ROUTE
    team = stage.team
    artifact_type = stage.artifact_type
    _atpg_simulation_file = "atpg-sim-input.json"
    outputs = (
        "{component}.gds",
        "{component}.lib",
        "{component}.lef",
        "routed.v",
        _atpg_simulation_file,
    )

    @property
    def gds(self) -> Path:
        return self._file(f"{self.ref.component}.gds")

    @property
    def liberty(self) -> Path:
        return self._file(f"{self.ref.component}.lib")

    @property
    def lef(self) -> Path:
        return self._file(f"{self.ref.component}.lef")

    @property
    def routed_netlist(self) -> Path:
        return self._file("routed.v")

    @property
    def atpg_simulation_data(self) -> Path:
        """Backend handoff data for ATPG vector simulation."""
        return self._file(self._atpg_simulation_file)


class DftSimulationPackage(ToolPackage):
    stage = StageName.DFT_SIM
    team = stage.team
    artifact_type = stage.artifact_type
    outputs = ("vectors.json",)

    @property
    def vectors(self) -> Path:
        return self._file("vectors.json")
