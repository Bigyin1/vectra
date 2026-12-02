from vectra_stub_flow.packages import StageName
from vectra_stub_flow.runtime import StageRecipe


class Recipe(StageRecipe):
    name = "demo.cpu.dft.scan"
    stage = StageName.SCAN_TCL
    upstream = {StageName.SYNTH: StageName.SYNTH.ref("demo", "cpu", version="1.0")}
