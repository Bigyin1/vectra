from vectra_stub_flow.packages import StageName
from vectra_stub_flow.runtime import StageRecipe


class Recipe(StageRecipe):
    name = "demo.soc.be.result"
    stage = StageName.ROUTE
    upstream = {
        StageName.SYNTH: StageName.SYNTH.ref("demo", "soc", version="1.0"),
        StageName.SCAN_TCL: StageName.SCAN_TCL.ref("demo", "soc", version="1.0"),
    }
    requires_packages = ("demo.backend-scripts/1.0",)
