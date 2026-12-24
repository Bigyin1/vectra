from vectra.api import RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.cpu"
    version = "1.0"
    types = ("hard-macro",)
    requires = ("demo.stdlib/1.0",)
