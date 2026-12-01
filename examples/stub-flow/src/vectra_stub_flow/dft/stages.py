"""DFT stage definitions and source preparation."""

from vectra.api.catalog import Catalog
from vectra.api.records import Ref
from vectra.api.rtl import RtlPackage, source_list

from ..packages import (
    DftRtlPackage,
    DftSimulationPackage,
    LayoutPackage,
    NetlistPackage,
    ScanTclPackage,
)
from ..runtime import ExtraInputs, Stage


def _dft_sources(catalog: Catalog, rtl: Ref) -> ExtraInputs:
    sources = source_list(catalog, rtl, exclude_macros=True)
    return {"sources": [path.name for path in sources.files]}, ()


STAGES = (
    Stage(DftRtlPackage, (RtlPackage,), _dft_sources),
    Stage(ScanTclPackage, (NetlistPackage,)),
    Stage(DftSimulationPackage, (LayoutPackage,)),
)
