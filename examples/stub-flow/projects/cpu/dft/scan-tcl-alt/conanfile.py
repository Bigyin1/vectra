from vectra_stub_flow.packages import Stage
from vectra_stub_flow.recipes import ScanTclRecipe


class Recipe(ScanTclRecipe):
    component = "demo-cpu"
    version = "1.2"
    upstream = {Stage.SYNTH: "2.1"}
