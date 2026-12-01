from vectra.api.recipes import RtlRecipe
from vectra.api.rtl import RtlKind, RtlMetadata


class Recipe(RtlRecipe):
    name = "demo.stdlib"
    version = "1.0"
    rtl = RtlMetadata(RtlKind.SOFT_IP)
