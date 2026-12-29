from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu"
    version = "1.0"
    track_sources = True
    pkg_types = (
        "rtl",
        "hard-macro",
    )
    requires = ("demo.stdlib/1.0",)
