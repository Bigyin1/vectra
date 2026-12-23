from vectra.api.recipes import RtlRecipe
from vectra.api.records import ComponentKind


class Recipe(RtlRecipe):
    name = "demo.techlib.tech.library"
    version = "1.0"
    track_sources = False
    component_kind = ComponentKind.TECHLIB
    output_schema = "output.yaml"
