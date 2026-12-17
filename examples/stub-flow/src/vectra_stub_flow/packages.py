"""Input summaries and the physical packages used by the stub flow."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, TypeVar

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON, ComponentKind, Record, Ref
from vectra.api.rtl import RtlPackage

if TYPE_CHECKING:
    from vectra.api.catalog import Catalog


def input_summary(ref: Ref, file_names: Iterable[str]) -> dict[str, JSON]:
    """Report a package reference and its file names without opening the files."""
    return {"ref": str(ref), "files": tuple(sorted(file_names))}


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
