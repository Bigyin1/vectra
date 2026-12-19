from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.PnR
    component = "demo-soc"
    upstream = {
        HardMacro.Synthesis: "1.0",
        HardMacro.ScanTcl: "1.0",
    }
    requires_packages = ("backend-scripts/1.0",)
