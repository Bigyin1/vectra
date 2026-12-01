from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.be.result"
    stage = StageName.ROUTE
    upstream = {
        StageName.SYNTH: StageName.SYNTH.ref("demo", "cpu", version="1.0"),
        StageName.SCAN_TCL: StageName.SCAN_TCL.ref("demo", "cpu", version="1.0"),
    }
