from vectra_stub_flow.packages import StageName

from vectra.api.recipes import RtlRecipe
from vectra.api.rtl import RtlKind, RtlMetadata


class Recipe(RtlRecipe):
    name = "demo.stdlib"
    version = "1.0"
    stage = StageName.RTL
    rtl = RtlMetadata(RtlKind.SOFT_IP)
