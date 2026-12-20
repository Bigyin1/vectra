from vectra_stub_flow import HardMacro


class Recipe(HardMacro.PnRRecipe):
    name = "demo-cpu-pnr"
    version = "1.0"
    upstream = ("demo-cpu-synth/1.0", "demo-cpu-scan-tcl/1.0")
    output_name = "demo-cpu"
