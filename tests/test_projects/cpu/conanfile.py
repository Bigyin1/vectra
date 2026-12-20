from vectra_rtl.recipes import RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.cpu"
    version = "1.0"
    requires = ("demo.stdlib/1.0",)
