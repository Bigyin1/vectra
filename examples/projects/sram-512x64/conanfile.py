from vectra.api.recipes import RtlRecipe
from vectra.api.records import ComponentKind


class Recipe(RtlRecipe):
    name = "demo.sram-512x64.mem.result"
    version = "1.0"
    track_sources = False
    component_kind = ComponentKind.COMPILED_MEMORY
    output_schema = "output.yaml"
