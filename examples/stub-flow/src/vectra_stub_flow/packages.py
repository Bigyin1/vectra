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


class StageName(str, Enum):
    RTL = "rtl"
    DFT_RTL = "dft-rtl"
    SYNTH = "synth"
    SCAN_TCL = "scan-tcl"
    ROUTE = "route"
    DFT_SIM = "dft-sim"


class ArtifactType(str, Enum):
    DFT_RTL = "output"
    NETLIST = "netlist"
    SCAN_TCL = "scan"
    LAYOUT = "lib-lef"
    VECTORS = "vectors"


class ToolPackage:
    """A tool stage result with typed access to its published files."""

    stage: ClassVar[StageName]
    team: ClassVar[Team]
    artifact_type: ClassVar[ArtifactType]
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
    team = Team.DFT
    artifact_type = ArtifactType.DFT_RTL
    outputs = ("dft.sv",)

    @property
    def rtl(self) -> Path:
        return self._file("dft.sv")


class NetlistPackage(ToolPackage):
    stage = StageName.SYNTH
    team = Team.BE
    artifact_type = ArtifactType.NETLIST
    outputs = ("netlist.v",)

    @property
    def netlist(self) -> Path:
        return self._file("netlist.v")


class ScanTclPackage(ToolPackage):
    stage = StageName.SCAN_TCL
    team = Team.DFT
    artifact_type = ArtifactType.SCAN_TCL
    outputs = ("scan.tcl",)

    @property
    def scan_tcl(self) -> Path:
        return self._file("scan.tcl")


class LayoutPackage(ToolPackage):
    stage = StageName.ROUTE
    team = Team.BE
    artifact_type = ArtifactType.LAYOUT
    outputs = ("{component}.gds", "{component}.lib", "{component}.lef", "routed.v")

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


class DftSimulationPackage(ToolPackage):
    stage = StageName.DFT_SIM
    team = Team.DFT
    artifact_type = ArtifactType.VECTORS
    outputs = ("vectors.json",)

    @property
    def vectors(self) -> Path:
        return self._file("vectors.json")
