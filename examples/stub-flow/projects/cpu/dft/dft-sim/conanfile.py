from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.DftSimulation
    component = "demo-cpu"
    upstream = {HardMacro.PnR: "1.0"}
