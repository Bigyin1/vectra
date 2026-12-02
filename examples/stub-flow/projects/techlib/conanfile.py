from vectra.api.recipes import RtlRecipe
from vectra.api.records import ComponentKind
from vectra.api.rtl import RtlMetadata


class Recipe(RtlRecipe):
    name = "demo.techlib.tech.library"
    version = "1.0"
    track_sources = False
    rtl = RtlMetadata(ComponentKind.TECHLIB)
    artifacts = {
        "rtl/modules.yml": "rtl/modules.yml",
        "rtl/stdcells.sv": "rtl/stdcells.sv",
        "techlib.lib": "techlib.lib",
        "techlib.lef": "techlib.lef",
        "techlib.gds": "techlib.gds",
    }
