from vectra_stub_flow import HardMacro


class Recipe(HardMacro.SynthesisRecipe):
    component = "demo-cpu"
    version = "2.1"
    upstream = {HardMacro.Stage.DFT_RTL: "1.1"}
