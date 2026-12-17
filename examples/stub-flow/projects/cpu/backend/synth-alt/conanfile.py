from vectra_stub_flow.packages import StageName
from vectra_stub_flow.runtime import StageRecipe


class Recipe(StageRecipe):
    name = "demo.cpu.be.netlist"
    version = "2.1"
    stage = StageName.SYNTH
    upstream = {StageName.DFT_RTL: StageName.DFT_RTL.ref("demo", "cpu", version="1.1")}
