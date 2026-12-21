from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Macro, Memory, Rtl, TechLib


class Recipe(HardMacro.RtlRecipe):
    name = "demo-soc--rtl"
    version = "1.0"
    inputs = (
        Macro(rtl="demo-cpu--rtl/1.0", pnr="demo-cpu--pnr/1.0"),
        Rtl("stdlib/1.0"),
        Rtl("irq-router/1.0"),
        Memory("sram-256x32/1.0"),
        Memory("sram-512x64/1.0"),
        TechLib("techlib/1.0"),
    )
