from types import MappingProxyType

from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.be.lib-lef"
    stage = StageName.ROUTE
    upstream = MappingProxyType(
        {
            StageName.SYNTH: "demo.cpu.be.netlist/1.0",
            StageName.SCAN_TCL: "demo.cpu.dft.scan/1.0",
        }
    )
