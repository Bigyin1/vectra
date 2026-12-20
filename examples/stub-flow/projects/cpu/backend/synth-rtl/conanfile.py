from vectra_stub_flow import HardMacro


class Recipe(HardMacro.SynthesisRecipe):
    name = "demo-cpu-synth"
    version = "4.0"
    upstream = ("demo-cpu/1.0",)
