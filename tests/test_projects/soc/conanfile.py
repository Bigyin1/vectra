from vectra.api.recipes import RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.soc.rtl.default"
    version = "1.0"
    requires_packages = ("demo.cpu.rtl.default/1.0",)
