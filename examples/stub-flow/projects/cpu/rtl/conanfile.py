from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import SoftRtl


class Recipe(HardMacro.RtlRecipe):
    name = "demo-cpu"
    version = "1.0"
    inputs = (SoftRtl("stdlib/1.0"),)
