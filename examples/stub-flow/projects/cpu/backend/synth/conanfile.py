from vectra_stub_flow import HardMacro


class Recipe(HardMacro.SynthesisRecipe):
    component = "demo-cpu"
    upstream = {HardMacro.Stage.DFT_RTL: "1.0"}
