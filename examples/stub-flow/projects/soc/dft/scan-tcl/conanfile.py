from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.ScanTcl
    component = "demo-soc"
    upstream = {HardMacro.Synthesis: "1.0"}
