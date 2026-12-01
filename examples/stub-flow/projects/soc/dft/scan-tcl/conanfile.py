from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.scan"
    stage = StageName.SCAN_TCL
    upstream = {StageName.SYNTH: "demo.soc.be.netlist/1.0"}
