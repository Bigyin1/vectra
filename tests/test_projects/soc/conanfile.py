from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    pkg_types = ("rtl",)
    name = "demo.soc.rtl"
    version = "1.0"
    requires = ("demo.cpu.rtl/1.0",)
