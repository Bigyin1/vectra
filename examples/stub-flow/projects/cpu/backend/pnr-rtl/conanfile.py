from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-cpu-pnr"
    version = "4.0"
    stage = HardMacro.PnR
    requires = ("demo-cpu-synth/4.0",)
    output_name = "demo-cpu"
