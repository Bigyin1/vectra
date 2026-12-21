from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Rtl


class Recipe(HardMacro.RtlRecipe):
    name = "demo-cpu--rtl"
    version = "1.0"
    inputs = (Rtl("stdlib/1.0"),)
