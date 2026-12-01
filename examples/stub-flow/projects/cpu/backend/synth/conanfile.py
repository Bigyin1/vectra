from types import MappingProxyType

from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.be.netlist"
    stage = StageName.SYNTH
    upstream = MappingProxyType({StageName.DFT_RTL: "demo.cpu.dft.output/1.0"})
