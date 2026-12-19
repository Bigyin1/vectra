from vectra_stub_flow import HardMacro


class Recipe(HardMacro.ScanTclRecipe):
    component = "demo-cpu"
    upstream = {HardMacro.Synthesis: "1.0"}
