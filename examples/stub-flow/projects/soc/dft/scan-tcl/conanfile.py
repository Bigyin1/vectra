from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.scan"
    stage = StageName.SCAN_TCL
    upstream = {StageName.SYNTH: StageName.SYNTH.ref("demo", "soc", version="1.0")}
