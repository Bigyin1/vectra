from vectra_stub_flow.packages import StageName
from vectra_stub_flow.runtime import StageRecipe


class Recipe(StageRecipe):
    name = "demo.cpu.be.result"
    version = "3.2"
    stage = StageName.ROUTE
    upstream = {
        StageName.SYNTH: StageName.SYNTH.ref("demo", "cpu", version="2.1"),
        StageName.SCAN_TCL: StageName.SCAN_TCL.ref("demo", "cpu", version="1.2"),
    }
