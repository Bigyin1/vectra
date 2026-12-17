"""Physical packages used by the stub flow."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from vectra.api.errors import InvalidPackage
from vectra.api.records import ComponentKind, Record
from vectra.api.rtl import RtlPackage


class _PhysicalPackage(RtlPackage):
    """Use a component's RTL model and physical views through the same object."""

    kind: ClassVar[ComponentKind]

    def __init__(self, record: Record) -> None:
        if record.component_kind is not self.kind:
            raise InvalidPackage(f"{record.ref} is not a {self.kind.value} component")
        super().__init__(record)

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


@dataclass(frozen=True)
class PhysicalFiles:
    """One view across the selected macros and technology libraries."""

    macros: tuple[Path, ...]
    libraries: tuple[Path, ...]
