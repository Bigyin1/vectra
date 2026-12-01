from vectra.api.recipes import RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.cpu.rtl.default"
    version = "1.0"
    requires_packages = ("demo.stdlib.rtl.default/1.0",)
