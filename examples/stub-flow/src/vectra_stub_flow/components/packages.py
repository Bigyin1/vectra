"""Physical packages used by the stub flow."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from vectra_rtl import RtlPackage

from vectra.api.errors import InvalidPackage
from vectra.api.records import Record, Ref
from vectra.api.runtime import Package


class PhysicalLayout(ABC):
    """Physical views shared by compiled memories and implementation results."""

    @property
    @abstractmethod
    def ref(self) -> Ref: ...

    @property
    @abstractmethod
    def primary_ref(self) -> Ref: ...

    @property
    @abstractmethod
    def liberty(self) -> Path: ...

    @property
    @abstractmethod
    def lef(self) -> Path: ...

    @property
    @abstractmethod
    def gds(self) -> Path: ...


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

    schema_version = "1.0"


class CompiledMemoryPackage(_PhysicalPackage, RtlPackage, PhysicalLayout):
    """One compiled memory configuration with its own physical views."""

    def __init__(self, record: Record) -> None:
        super().__init__(record)
        if self.component_kind != "compiled-memory":
            raise InvalidPackage(f"{record.ref} is not a compiled-memory component")


@dataclass(frozen=True)
class PhysicalFiles:
    """One view across the selected macros and technology libraries."""

    macros: tuple[Path, ...]
    libraries: tuple[Path, ...]
