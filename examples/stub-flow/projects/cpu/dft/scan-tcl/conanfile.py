from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.ScanTcl
    component = "demo-cpu"
    upstream = {HardMacro.Synthesis: "1.0"}
