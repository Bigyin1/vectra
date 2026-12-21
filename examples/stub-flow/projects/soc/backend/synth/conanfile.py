from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Memory, TclScripts, TechLib, dft_rtl, pnr


class Recipe(HardMacro.SynthesisRecipe):
    name = "demo-soc--synth"
    version = "1.0"
    inputs = (
        dft_rtl("demo-soc--dft-rtl/1.0"),
        pnr("demo-cpu--pnr/1.0", pin=True),
        Memory("sram-256x32/1.0"),
        Memory("sram-512x64/1.0"),
        TechLib("techlib/1.0"),
        TclScripts("backend-scripts/1.0"),
    )
