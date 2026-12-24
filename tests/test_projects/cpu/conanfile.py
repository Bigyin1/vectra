from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    pkg_types = ("rtl",)
    name = "demo.cpu.rtl"
    version = "1.0"
    requires = ("demo.stdlib.rtl/1.0",)
