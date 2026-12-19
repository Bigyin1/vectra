from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.PnR
    component = "demo-cpu"
    version = "4.0"
    upstream = {HardMacro.Synthesis: "4.0"}
