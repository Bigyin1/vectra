from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.DftInsertion
    component = "demo-cpu"
    version = "1.1"
    upstream = {HardMacro.RTL: "1.0"}
