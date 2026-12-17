from vectra_stub_flow import HardMacro


class Recipe(HardMacro.ScanTclRecipe):
    component = "demo-cpu"
    version = "4.0"
    upstream = {HardMacro.Stage.SYNTH: "4.0"}
