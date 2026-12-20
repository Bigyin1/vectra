from vectra_stub_flow import HardMacro


class Recipe(HardMacro.PnRRecipe):
    name = "demo-cpu-pnr"
    version = "3.2"
    upstream = ("demo-cpu-synth/2.1", "demo-cpu-scan-tcl/1.2")
    output_name = "demo-cpu"
