from vectra_stub_flow.packages import StageName
from vectra_stub_flow.runtime import StageRecipe


class Recipe(StageRecipe):
    name = "demo.soc.be.netlist"
    stage = StageName.SYNTH
    upstream = {StageName.DFT_RTL: StageName.DFT_RTL.ref("demo", "soc", version="1.0")}
    requires_packages = ("demo.backend-scripts/1.0",)
