"""Stub Flow treats hard macros and compiled memories as physical blocks."""

from vectra_cells import MemoryModel
from vectra_rtl import RtlResolver, RtlSources

from vectra.api.errors import InvalidPackage
from vectra.api.runtime import Interface, Package


class HardMacroRtl(Interface):
    id = "stub.hard-macro"
    version = "1.0"


def is_physical_block(package: Package) -> bool:
    return package.has_interface(HardMacroRtl) or package.has_interface(MemoryModel)


def _tops(package: Package) -> tuple[str, ...]:
    metadata = package.interface(RtlSources).metadata
    if metadata is None or metadata.top is None:
        raise InvalidPackage(f"Physical block {package.ref} requires a fixed RTL top")
    return (metadata.top,)


PHYSICAL_RTL = RtlResolver(
    select=lambda package: not is_physical_block(package),
    stop_at=is_physical_block,
    blackboxes=_tops,
)
