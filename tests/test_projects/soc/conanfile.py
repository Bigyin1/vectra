from vectra_rtl.recipes import RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.soc"
    version = "1.0"
    requires = ("demo.cpu/1.0",)
