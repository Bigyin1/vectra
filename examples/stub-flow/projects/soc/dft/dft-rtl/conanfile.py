from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.output"
    stage = StageName.DFT_RTL
    upstream = {StageName.RTL: "demo.soc/1.0"}
