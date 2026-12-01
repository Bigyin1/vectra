from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.scan"
    stage = StageName.SCAN_TCL
    upstream = {StageName.SYNTH: StageName.SYNTH.ref("demo", "cpu", version="1.0")}
