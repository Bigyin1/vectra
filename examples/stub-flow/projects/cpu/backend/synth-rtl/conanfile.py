from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Rtl


class Recipe(HardMacro.SynthesisRecipe):
    name = "demo-cpu--synth"
    version = "4.0"
    inputs = (Rtl.own("1.0"),)
