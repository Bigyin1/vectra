from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import rtl


class Recipe(HardMacro.SynthesisRecipe):
    name = "demo-cpu--synth"
    version = "4.0"
    inputs = (rtl("demo-cpu--rtl/1.0"),)
