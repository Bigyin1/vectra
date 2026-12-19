from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.PnR
    component = "demo-cpu"
    upstream = {
        HardMacro.Synthesis: "1.0",
        HardMacro.ScanTcl: "1.0",
    }
