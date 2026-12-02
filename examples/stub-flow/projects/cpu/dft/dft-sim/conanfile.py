from vectra_stub_flow.packages import StageName
from vectra_stub_flow.runtime import StageRecipe


class Recipe(StageRecipe):
    name = "demo.cpu.dft.vectors"
    stage = StageName.DFT_SIM
    upstream = {StageName.ROUTE: StageName.ROUTE.ref("demo", "cpu", version="1.0")}
