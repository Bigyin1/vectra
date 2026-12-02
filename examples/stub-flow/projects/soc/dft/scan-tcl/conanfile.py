from vectra_stub_flow.packages import StageName
from vectra_stub_flow.runtime import StageRecipe


class Recipe(StageRecipe):
    name = "demo.soc.dft.scan"
    stage = StageName.SCAN_TCL
    upstream = {StageName.SYNTH: StageName.SYNTH.ref("demo", "soc", version="1.0")}
