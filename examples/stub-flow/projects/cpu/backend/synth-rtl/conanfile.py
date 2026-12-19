from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.Synthesis
    component = "demo-cpu"
    version = "4.0"
    upstream = {HardMacro.RTL: "1.0"}
