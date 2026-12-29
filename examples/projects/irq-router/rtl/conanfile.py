from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.irq-router"
    track_sources = True
    pkg_types = (
        "rtl",
        "soft-ip",
    )
    version = "1.0"
