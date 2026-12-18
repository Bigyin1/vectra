from vectra_stub_flow import HardMacro


class Recipe(HardMacro.ScanTclRecipe):
    component = "demo-cpu"
    upstream = {HardMacro.Stage.SYNTH: "1.0"}
