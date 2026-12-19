from vectra_stub_flow import HardMacro


class Recipe(HardMacro.SynthesisRecipe):
    component = "demo-cpu"
    version = "2.1"
    upstream = {HardMacro.DftInsertion: "1.1"}
