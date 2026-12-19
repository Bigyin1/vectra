from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.PnR
    component = "demo-cpu"
    version = "3.2"
    upstream = {
        HardMacro.Synthesis: "2.1",
        HardMacro.ScanTcl: "1.2",
    }
