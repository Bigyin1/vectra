from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.ScanTcl
    component = "demo-cpu"
    version = "1.2"
    upstream = {HardMacro.Synthesis: "2.1"}
