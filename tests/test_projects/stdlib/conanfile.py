from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    pkg_types = ("rtl",)
    name = "demo.stdlib.rtl"
    version = "1.0"
    requires = ()
