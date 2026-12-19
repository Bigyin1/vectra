from vectra_stub_flow import HardMacro


class Recipe(HardMacro.SynthesisRecipe):
    component = "demo-cpu"
    upstream = {HardMacro.DftInsertion: "1.0"}
