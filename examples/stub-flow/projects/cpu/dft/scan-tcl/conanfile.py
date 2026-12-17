from vectra_stub_flow.packages import Stage
from vectra_stub_flow.recipes import ScanTclRecipe


class Recipe(ScanTclRecipe):
    component = "demo-cpu"
    upstream = {Stage.SYNTH: "1.0"}
