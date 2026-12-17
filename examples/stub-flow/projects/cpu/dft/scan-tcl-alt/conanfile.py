from vectra_stub_flow import HardMacro


class Recipe(HardMacro.ScanTclRecipe):
    component = "demo-cpu"
    version = "1.2"
    upstream = {HardMacro.Stage.SYNTH: "2.1"}
