from vectra_stub_flow import HardMacro


class Recipe(HardMacro.PnRWithScanRecipe):
    component = "demo-cpu"
    upstream = {
        HardMacro.Synthesis: "1.0",
        HardMacro.ScanTcl: "1.0",
    }
