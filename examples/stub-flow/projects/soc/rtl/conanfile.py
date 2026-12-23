from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Macro, rtl


class Recipe(HardMacro.RtlRecipe):
    name = "demo-soc--rtl"
    version = "1.0"
    inputs = (
        Macro("demo-cpu", rtl="1.0", pnr="1.0"),
        rtl.source("stdlib/1.0"),
        rtl.source("irq-router/1.0"),
        rtl.memory("sram-256x32/1.0"),
        rtl.memory("sram-512x64/1.0"),
        rtl.technology("techlib/1.0"),
    )
