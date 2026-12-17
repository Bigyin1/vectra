from vectra_stub_flow.packages import Stage
from vectra_stub_flow.recipes import SynthesisRecipe


class Recipe(SynthesisRecipe):
    component = "demo-cpu"
    version = "2.1"
    upstream = {Stage.DFT_RTL: "1.1"}
