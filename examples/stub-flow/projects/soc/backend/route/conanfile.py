from vectra_stub_flow.packages import StageName

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.be.lib-lef"
    stage = StageName.ROUTE
    upstream = {
        StageName.SYNTH: StageName.SYNTH.ref("demo", "soc", version="1.0"),
        StageName.SCAN_TCL: StageName.SCAN_TCL.ref("demo", "soc", version="1.0"),
    }
    requires_packages = ("demo.backend-scripts/1.0", "demo.cpu.be.lib-lef/1.0")
