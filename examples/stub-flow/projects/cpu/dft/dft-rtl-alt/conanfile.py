from vectra_stub_flow import HardMacro


class Recipe(HardMacro.DftInsertionRecipe):
    component = "demo-cpu"
    version = "1.1"
    upstream = {HardMacro.Stage.RTL: "1.0"}
