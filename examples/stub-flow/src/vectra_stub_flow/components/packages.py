"""Physical packages used by the stub flow."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from vectra_rtl import RtlPackage

from vectra.api.errors import InvalidPackage
from vectra.api.records import Record
from vectra.api.runtime import Package


class _PhysicalPackage(Package):
    """Read physical views published in a package or linked from shared storage."""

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

    schema_id = "stub.techlib"
    schema_version = "1.0"


class CompiledMemoryPackage(_PhysicalPackage, RtlPackage):
    """One compiled memory configuration with its own physical views."""

    schema_id = "stub.memory"
    schema_version = "1.0"

    def __init__(self, record: Record) -> None:
        super().__init__(record)
        if self.rtl_kind != "compiled-memory":
            raise InvalidPackage(f"{record.ref} is not a compiled-memory component")


@dataclass(frozen=True)
class PhysicalFiles:
    """One view across the selected macros and technology libraries."""

    macros: tuple[Path, ...]
    libraries: tuple[Path, ...]
