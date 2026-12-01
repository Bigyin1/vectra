"""DFT stage declarations."""

from vectra.api.rtl import RtlPackage

from ..packages import (
    DftRtlPackage,
    DftSimulationPackage,
    LayoutPackage,
    NetlistPackage,
    ScanTclPackage,
)
from ..runtime import Stage
from .context import DftContext

STAGES = (
    Stage(
        DftRtlPackage,
        (RtlPackage,),
        context_type=DftContext,
        prepare=DftContext.insertion_inputs,
    ),
    Stage(ScanTclPackage, (NetlistPackage,), context_type=DftContext),
    Stage(DftSimulationPackage, (LayoutPackage,), context_type=DftContext),
)
