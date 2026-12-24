from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.sram-256x32.mem.result"
    version = "1.0"
    track_sources = False
    pkg_types = (
        "rtl",
        "compiled-memory",
    )
    outputs = "outputs.yaml"
