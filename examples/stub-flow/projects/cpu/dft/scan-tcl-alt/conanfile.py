from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-cpu-scan-tcl"
    version = "1.2"
    stage = HardMacro.ScanTcl
    requires = ("demo-cpu-synth/2.1",)
