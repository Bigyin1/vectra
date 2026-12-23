"""Select native RTL inputs from metadata without fetching files."""

from vectra.api.package import Package
from vectra.api.records import Record


def has_rtl_inputs(package: Package | Record) -> bool:
    """A native interface can expose a checkout or packaged models."""
    return "vectra.rtl" in package.interfaces and (
        package.has_source or any(name.startswith("rtl/") for name in package.file_names)
    )
