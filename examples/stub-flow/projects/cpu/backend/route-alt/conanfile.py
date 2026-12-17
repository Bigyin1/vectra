from vectra_stub_flow.packages import Stage
from vectra_stub_flow.recipes import RouteRecipe


class Recipe(RouteRecipe):
    component = "demo-cpu"
    version = "3.2"
    upstream = {
        Stage.SYNTH: "2.1",
        Stage.SCAN_TCL: "1.2",
    }
