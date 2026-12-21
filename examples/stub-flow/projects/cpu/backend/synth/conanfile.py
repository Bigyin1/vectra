from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import DftRtl


class Recipe(HardMacro.SynthesisRecipe):
    name = "demo-cpu--synth"
    version = "1.0"
    inputs = (DftRtl("demo-cpu--dft-rtl/1.0"),)
