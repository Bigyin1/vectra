from vectra.api import ComponentKind, RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.sram-256x32.mem.result"
    version = "1.0"
    track_sources = False
    component_kind = ComponentKind.COMPILED_MEMORY
    output_schema = "output.yaml"
