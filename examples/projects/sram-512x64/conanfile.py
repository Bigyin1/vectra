from vectra.api import RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.sram-512x64.mem.result"
    version = "1.0"
    track_sources = False
    types = ("compiled-memory",)
    outputs = "outputs.yaml"
