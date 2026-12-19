from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.Synthesis
    component = "demo-cpu"
    version = "2.1"
    upstream = {HardMacro.DftInsertion: "1.1"}
