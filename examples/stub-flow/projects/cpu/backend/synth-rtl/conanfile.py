from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-cpu-synth"
    version = "4.0"
    stage = HardMacro.Synthesis
    upstream = ("demo-cpu/1.0",)
