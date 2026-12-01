from vectra.api.recipes import RtlRecipe
from vectra.api.rtl import RtlKind, RtlMetadata


class Recipe(RtlRecipe):
    name = "demo.cpu"
    version = "1.0"
    rtl = RtlMetadata(RtlKind.HARD_MACRO, top="cpu", targets=("SYN",))
    requires_packages = ("demo.stdlib/1.0",)
