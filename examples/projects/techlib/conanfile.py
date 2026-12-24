from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.techlib.tech.library"
    version = "1.0"
    track_sources = False
    pkg_types = (
        "rtl",
        "techlib",
    )
    outputs = "outputs.yaml"
