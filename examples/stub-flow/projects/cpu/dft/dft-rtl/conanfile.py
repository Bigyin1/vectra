from types import MappingProxyType

from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.output"
    stage = StageName.DFT_RTL
    upstream = MappingProxyType({StageName.RTL: "demo.cpu/1.0"})
