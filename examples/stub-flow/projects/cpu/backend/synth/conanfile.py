from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.be.netlist"
    stage = StageName.SYNTH
    upstream = {StageName.DFT_RTL: StageName.DFT_RTL.ref("demo", "cpu", version="1.0")}
