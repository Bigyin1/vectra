from vectra_stub_flow import HardMacro


class Recipe(HardMacro.RouteRecipe):
    component = "demo-cpu"
    version = "3.2"
    upstream = {
        HardMacro.Stage.SYNTH: "2.1",
        HardMacro.Stage.SCAN_TCL: "1.2",
    }
