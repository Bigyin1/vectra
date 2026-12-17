from vectra_stub_flow.packages import Stage
from vectra_stub_flow.recipes import DftSimulationRecipe


class Recipe(DftSimulationRecipe):
    component = "demo-cpu"
    upstream = {Stage.ROUTE: "1.0"}
