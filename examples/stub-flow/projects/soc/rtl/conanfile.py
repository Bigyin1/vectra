from vectra_stub_flow.packages import StageName

from vectra.api.recipes import RtlRecipe
from vectra.api.rtl import RtlKind, RtlMetadata


class Recipe(RtlRecipe):
    name = "demo.soc"
    version = "1.0"
    stage = StageName.RTL
    rtl = RtlMetadata(RtlKind.HARD_MACRO, top="soc", targets=("SYN",))
    requires_packages = (
        "demo.cpu/1.0",
        "demo.stdlib/1.0",
        "demo.irq-router/1.0",
        "demo.sram-256x32.mem.result/1.0",
        "demo.sram-512x64.mem.result/1.0",
        "demo.techlib.tech.library/1.0",
    )
