from vectra_stub_flow import HardMacro


class Recipe(HardMacro.ScanTclRecipe):
    name = "demo-soc-scan-tcl"
    version = "1.0"
    upstream = ("demo-soc-synth/1.0",)
