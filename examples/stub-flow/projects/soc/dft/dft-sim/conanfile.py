from vectra_stub_flow import HardMacro


class Recipe(HardMacro.DftSimulationRecipe):
    component = "demo-soc"
    upstream = {HardMacro.Stage.ROUTE: "1.0"}
