from vectra_stub_flow.packages import Stage
from vectra_stub_flow.recipes import DftInsertionRecipe


class Recipe(DftInsertionRecipe):
    component = "demo-cpu"
    version = "1.1"
    upstream = {Stage.RTL: "1.0"}
