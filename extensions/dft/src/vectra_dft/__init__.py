"""Published results of DFT insertion, scan Tcl and vector simulation."""

from vectra.api.errors import InvalidPackage
from vectra.api.runtime import Artifact, Context, Dependencies, Interface, Package


class DftRtl(Interface):
    id = "vectra.dft.rtl"
    version = "1.0"
    rtl = Artifact("dft-rtl")


class ScanTcl(Interface):
    id = "vectra.dft.scan-tcl"
    version = "1.0"
    scan_tcl = Artifact("scan-tcl")


class DftSimulation(Interface):
    id = "vectra.dft.simulation"
    version = "1.0"
    vectors = Artifact()


def scan_tcl(ctx: Context, netlist: Package, *, scripts: Dependencies) -> ScanTcl | None:
    """Select an optional scan script built from the given netlist."""
    matches = scripts.all(ScanTcl)
    if len(matches) > 1:
        raise InvalidPackage("Expected at most one Scan Tcl input")
    if not matches:
        return None
    script = matches[0]
    if not ctx.built_from(script, netlist):
        raise InvalidPackage(f"{script.ref} does not depend on {netlist.ref}")
    return script
