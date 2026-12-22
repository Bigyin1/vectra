"""Stub Flow treats hard macros and compiled memories as physical blocks."""

from vectra_cells import MEMORY
from vectra_rtl import RtlResolver, RtlSources

from vectra.api.errors import InvalidPackage
from vectra.api.runtime import Package

HARD_MACRO = "hard-macro"


def is_physical_block(package: Package) -> bool:
    if {
        "stub.hard-macro",
        "vectra.cells.memory",
        "vectra.cells.library",
    } & package.interfaces.keys():
        raise InvalidPackage(f"Republish {package.ref} with package tags and refresh the lockfile")
    return not package.tags.isdisjoint((HARD_MACRO, MEMORY))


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
