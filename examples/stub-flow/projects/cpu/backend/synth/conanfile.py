from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.Synthesis
    component = "demo-cpu"
    upstream = {HardMacro.DftInsertion: "1.0"}
