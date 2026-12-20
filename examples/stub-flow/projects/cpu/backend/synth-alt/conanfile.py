from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-cpu-synth"
    version = "2.1"
    stage = HardMacro.Synthesis
    upstream = ("demo-cpu-dft-rtl/1.1",)
