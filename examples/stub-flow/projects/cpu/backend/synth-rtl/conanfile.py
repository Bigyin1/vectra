from vectra_stub_flow import HardMacro


class Recipe(HardMacro.SynthesisRecipe):
    component = "demo-cpu"
    version = "4.0"
    upstream = {HardMacro.RTL: "1.0"}
