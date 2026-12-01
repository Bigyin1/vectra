from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.be.netlist"
    stage = StageName.SYNTH
    upstream = {StageName.DFT_RTL: StageName.DFT_RTL.ref("demo", "soc", version="1.0")}
    requires_packages = ("demo.backend-scripts/1.0", "demo.cpu.be.lib-lef/1.0")
