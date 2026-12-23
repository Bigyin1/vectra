from vectra.api.recipes import RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.soc.rtl"
    version = "1.0"
    requires = ("demo.cpu.rtl/1.0",)
