from vectra_stub_flow import HardMacro


class Recipe(HardMacro.RouteRecipe):
    component = "demo-soc"
    upstream = {
        HardMacro.Stage.SYNTH: "1.0",
        HardMacro.Stage.SCAN_TCL: "1.0",
    }
    requires_packages = ("backend-scripts/1.0",)
