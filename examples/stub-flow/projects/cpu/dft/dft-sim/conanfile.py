from types import MappingProxyType

from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.vectors"
    stage = StageName.DFT_SIM
    upstream = MappingProxyType({StageName.ROUTE: "demo.cpu.be.lib-lef/1.0"})
