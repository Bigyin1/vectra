from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-cpu-pnr"
    version = "3.2"
    stage = HardMacro.PnR
    requires = ("demo-cpu-synth/2.1", "demo-cpu-scan-tcl/1.2")
    output_name = "demo-cpu"
