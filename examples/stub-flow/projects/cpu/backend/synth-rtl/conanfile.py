from vectra_stub_flow import HardMacro


class Recipe(HardMacro.SynthesisRecipe):
    component = "demo-cpu"
    version = "4.0"
    upstream = {HardMacro.Stage.RTL: "1.0"}
