from vectra_stub_flow import HardMacro


class Recipe(HardMacro.DftInsertionRecipe):
    component = "demo-cpu"
    upstream = {HardMacro.RTL: "1.0"}
