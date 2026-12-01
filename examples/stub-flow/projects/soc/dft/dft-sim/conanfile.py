from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.vectors"
    stage = StageName.DFT_SIM
    upstream = {StageName.ROUTE: "demo.soc.be.lib-lef/1.0"}
