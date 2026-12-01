"""Backend stage declarations."""

from functools import partial

from ..packages import DftRtlPackage, LayoutPackage, NetlistPackage, ScanTclPackage
from ..runtime import Stage
from .context import BackendContext

STAGES = (
    Stage(
        NetlistPackage,
        (DftRtlPackage,),
        context_type=BackendContext,
        prepare=partial(BackendContext.macro_inputs, with_gds=False),
    ),
    Stage(
        LayoutPackage,
        (NetlistPackage, ScanTclPackage),
        context_type=BackendContext,
        prepare=partial(BackendContext.macro_inputs, with_gds=True),
    ),
)
