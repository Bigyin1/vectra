from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import dft_rtl


class Recipe(HardMacro.SynthesisRecipe):
    name = "demo-cpu--synth"
    version = "1.0"
    inputs = (dft_rtl("demo-cpu--dft-rtl/1.0"),)
