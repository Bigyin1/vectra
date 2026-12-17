"""Shared package coordinates and the base for typed tool results."""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, TypeVar

from vectra.api.errors import InvalidPackage
from vectra.api.records import ComponentKind, Record, Ref
from vectra.api.rtl import RtlPackage
from vectra.api.stages import StagePins

if TYPE_CHECKING:
    from vectra.api.catalog import Catalog


class OutputKind(str, Enum):
    """Base enum for the logical file roles defined by each team."""


class Stage(str, Enum):
    """Logical stages, independent of Conan names and artifact roles."""

    RTL = "rtl"
    DFT_RTL = "dft-rtl"
    SYNTH = "synth"
    SCAN_TCL = "scan-tcl"
    ROUTE = "route"
    DFT_SIM = "dft-sim"


class ToolPackage:
    """A tool stage result with typed access to its published files."""

    stage: ClassVar[Stage]
    required_outputs: ClassVar[frozenset[OutputKind]]
    external_outputs: ClassVar[frozenset[OutputKind]] = frozenset()

    def __init__(self, record: Record) -> None:
        payload = record.payload
        if not isinstance(payload, Mapping) or record.stage != self.stage.value:
            raise InvalidPackage(f"{record.ref} is not a result of stage {self.stage.value!r}")
        primary = record.primary_ref
        if primary is None:
            raise InvalidPackage(f"{record.ref} is missing the RTL reference")
        self._record = record
        self.rtl_ref = primary
        outputs = payload.get("outputs", {})
        if not isinstance(outputs, Mapping):
            raise InvalidPackage(f"{record.ref} has invalid output metadata")
        self._outputs = outputs

    @property
    def selected_stages(self) -> Mapping[str, StagePins]:
        return self._record.selected_stages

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


PhysicalT = TypeVar("PhysicalT", bound="_PhysicalPackage")


class _PhysicalPackage(RtlPackage):
    """Use a component's RTL model and physical views through the same object."""

    kind: ClassVar[ComponentKind]

    def __init__(self, record: Record) -> None:
        if record.component_kind is not self.kind:
            raise InvalidPackage(f"{record.ref} is not a {self.kind.value} component")
        super().__init__(record)

    @classmethod
    def for_rtl(
        cls: type[PhysicalT], catalog: Catalog, rtl: RtlPackage, *, lockfile: Path | None = None
    ) -> tuple[PhysicalT, ...]:
        """Get this kind of component among the selected RTL release's direct dependencies."""
        records = rtl.dependencies(catalog, kind=cls.kind, lockfile=lockfile)
        return tuple(cls(record) for record in records)

    @property
    def liberty(self) -> Path:
        return self._view("lib")

    @property
    def lef(self) -> Path:
        return self._view("lef")

    @property
    def gds(self) -> Path:
        return self._view("gds")

    def _view(self, extension: str) -> Path:
        name = f"{self.ref.package_name}.{extension}"
        try:
            return self.files[name]
        except KeyError as error:
            raise InvalidPackage(f"{self.ref} does not provide {name}") from error


class TechnologyLibrary(_PhysicalPackage):
    """Technology data consumed explicitly by tool stages."""

    kind = ComponentKind.TECHLIB


class CompiledMemoryPackage(_PhysicalPackage):
    """One compiled memory configuration with its own physical views."""

    kind = ComponentKind.COMPILED_MEMORY
