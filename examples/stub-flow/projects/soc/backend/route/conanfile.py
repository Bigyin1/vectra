from types import MappingProxyType

from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.be.lib-lef"
    stage = StageName.ROUTE
    upstream = MappingProxyType(
        {
            StageName.SYNTH: "demo.soc.be.netlist/1.0",
            StageName.SCAN_TCL: "demo.soc.dft.scan/1.0",
        }
    )
