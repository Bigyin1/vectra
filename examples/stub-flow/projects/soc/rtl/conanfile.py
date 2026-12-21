from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Macro, Memory, SoftRtl, TechLib


class Recipe(HardMacro.RtlRecipe):
    name = "demo-soc"
    version = "1.0"
    inputs = (
        Macro(rtl="demo-cpu/1.0", pnr="demo-cpu-pnr/1.0"),
        SoftRtl("stdlib/1.0"),
        SoftRtl("irq-router/1.0"),
        Memory("sram-256x32/1.0"),
        Memory("sram-512x64/1.0"),
        TechLib("techlib/1.0"),
    )
