from vectra.api.recipes import RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.cpu.rtl"
    version = "1.0"
    requires = ("demo.stdlib.rtl/1.0",)
