from vectra_stub_flow import HardMacro


class Recipe(HardMacro.PnRRecipe):
    component = "demo-cpu"
    version = "4.0"
    upstream = {HardMacro.Synthesis: "4.0"}
