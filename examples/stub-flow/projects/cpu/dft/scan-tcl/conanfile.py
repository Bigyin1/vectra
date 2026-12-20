from vectra_stub_flow import HardMacro


class Recipe(HardMacro.ScanTclRecipe):
    name = "demo-cpu-scan-tcl"
    version = "1.0"
    upstream = ("demo-cpu-synth/1.0",)
