from vectra.api.recipes import RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.soc"
    version = "1.0"
    requires_packages = ("demo.cpu/1.0",)
