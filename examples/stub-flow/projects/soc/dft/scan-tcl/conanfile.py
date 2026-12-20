from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-soc-scan-tcl"
    version = "1.0"
    stage = HardMacro.ScanTcl
    requires = ("demo-soc-synth/1.0",)
