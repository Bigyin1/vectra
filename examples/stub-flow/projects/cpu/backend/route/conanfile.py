from vectra_stub_flow.packages import Stage
from vectra_stub_flow.recipes import RouteRecipe


class Recipe(RouteRecipe):
    component = "demo-cpu"
    upstream = {
        Stage.SYNTH: "1.0",
        Stage.SCAN_TCL: "1.0",
    }
