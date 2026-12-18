from vectra_stub_flow import HardMacro


class Recipe(HardMacro.ScanTclRecipe):
    component = "demo-soc"
    upstream = {HardMacro.Stage.SYNTH: "1.0"}
