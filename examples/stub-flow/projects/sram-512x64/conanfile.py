from vectra.api.recipes import RtlRecipe
from vectra.api.records import ComponentKind
from vectra.api.rtl import RtlMetadata


class Recipe(RtlRecipe):
    name = "demo.sram-512x64.mem.result"
    version = "1.0"
    track_sources = False
    rtl = RtlMetadata(ComponentKind.COMPILED_MEMORY, top="sram_512x64")
    requires_packages = ("demo.techlib.tech.library/1.0",)
    artifacts = {
        "rtl/modules.yml": "rtl/modules.yml",
        "rtl/sram_512x64.sv": "rtl/sram_512x64.sv",
        "sram-512x64.lib": "sram-512x64.lib",
        "sram-512x64.lef": "sram-512x64.lef",
        "sram-512x64.gds": "sram-512x64.gds",
    }
