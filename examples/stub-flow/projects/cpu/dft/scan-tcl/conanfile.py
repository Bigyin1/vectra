from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-cpu-scan-tcl"
    version = "1.0"
    stage = HardMacro.ScanTcl
    upstream = ("demo-cpu-synth/1.0",)
