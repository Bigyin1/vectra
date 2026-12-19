from vectra_stub_flow import HardMacro


class Recipe(HardMacro.PnRRecipe):
    component = "demo-cpu"
    upstream = {
        HardMacro.Synthesis: "1.0",
        HardMacro.ScanTcl: "1.0",
    }
