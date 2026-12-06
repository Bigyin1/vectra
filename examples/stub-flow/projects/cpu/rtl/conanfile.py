from vectra_stub_flow.packages import StageName

from vectra.api.recipes import RtlRecipe
from vectra.api.records import ComponentKind
from vectra.api.rtl import RtlMetadata


class Recipe(RtlRecipe):
    name = "demo.cpu"
    version = "1.0"
    stage = StageName.RTL
    component_kind = ComponentKind.HARD_MACRO
    rtl = RtlMetadata(top="cpu")
    requires_packages = ("demo.stdlib/1.0",)
