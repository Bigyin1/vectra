from vectra_stub_flow.packages import StageName

from vectra.api.recipes import RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.irq-router"
    version = "1.0"
    stage = StageName.RTL
