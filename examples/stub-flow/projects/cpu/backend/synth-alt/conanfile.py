from vectra_stub_flow import HardMacro


class Recipe(HardMacro.SynthesisRecipe):
    name = "demo-cpu-synth"
    version = "2.1"
    upstream = ("demo-cpu-dft-rtl/1.1",)
