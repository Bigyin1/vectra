from vectra_stub_flow.packages import Stage
from vectra_stub_flow.recipes import SynthesisRecipe


class Recipe(SynthesisRecipe):
    component = "demo-soc"
    upstream = {Stage.DFT_RTL: "1.0"}
    requires_packages = ("backend-scripts/1.0",)
