from vectra.api import RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.techlib.tech.library"
    version = "1.0"
    track_sources = False
    types = ("techlib",)
    outputs = "outputs.yaml"
