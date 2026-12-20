from vectra_stub_flow import HardMacro


class Recipe(HardMacro.SynthesisRecipe):
    name = "demo-cpu-synth"
    version = "1.0"
    upstream = ("demo-cpu-dft-rtl/1.0",)
