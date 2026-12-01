"""DFT stage definitions and source preparation."""

from coreref.api.catalog import Catalog
from coreref.api.records import Ref
from coreref.api.rtl import source_list

from ..runtime import ExtraInputs, Stage


def _dft_sources(catalog: Catalog, rtl: Ref) -> ExtraInputs:
    sources = source_list(catalog, rtl, exclude_macros=True)
    return {"sources": [path.name for path in sources.files]}, ()


STAGES = {
    "dft-rtl": Stage(("rtl",), "dft", "output", ("dft.sv",), _dft_sources),
    "scan-tcl": Stage(("synth",), "dft", "scan", ("scan.tcl",)),
    "dft-sim": Stage(("route",), "dft", "vectors", ("vectors.json",)),
}
