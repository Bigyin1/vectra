from vectra.api.recipes import RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.cpu"
    version = "1.0"
    requires_packages = ("demo.stdlib/1.0",)
