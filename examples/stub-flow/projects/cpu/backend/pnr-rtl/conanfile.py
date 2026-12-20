from vectra_stub_flow import HardMacro


class Recipe(HardMacro.PnRRecipe):
    name = "demo-cpu-pnr"
    version = "4.0"
    upstream = ("demo-cpu-synth/4.0",)
    output_name = "demo-cpu"
