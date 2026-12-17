from vectra_stub_flow.packages import StageName
from vectra_stub_flow.runtime import StageRecipe


class Recipe(StageRecipe):
    name = "demo.cpu.dft.output"
    version = "1.1"
    stage = StageName.DFT_RTL
    upstream = {StageName.RTL: StageName.RTL.ref("demo", "cpu", version="1.0")}
