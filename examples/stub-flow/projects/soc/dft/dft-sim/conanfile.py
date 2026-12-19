from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.DftSimulation
    component = "demo-soc"
    upstream = {HardMacro.PnR: "1.0"}
