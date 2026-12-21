from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import DftRtl


class Recipe(HardMacro.SynthesisRecipe):
    name = "demo-cpu--synth"
    version = "2.1"
    inputs = (DftRtl("demo-cpu--dft-rtl/1.1"),)
