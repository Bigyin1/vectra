from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.vectors"
    stage = StageName.DFT_SIM
    upstream = {StageName.ROUTE: StageName.ROUTE.ref("demo", "cpu", version="1.0")}
