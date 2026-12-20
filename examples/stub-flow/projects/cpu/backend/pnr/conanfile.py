from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-cpu-pnr"
    version = "1.0"
    stage = HardMacro.PnR
    upstream = ("demo-cpu-synth/1.0", "demo-cpu-scan-tcl/1.0")
    output_name = "demo-cpu"
