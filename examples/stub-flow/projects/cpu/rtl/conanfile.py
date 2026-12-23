from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import rtl


class Recipe(HardMacro.RtlRecipe):
    name = "demo-cpu--rtl"
    version = "1.0"
    inputs = (rtl.source("stdlib/1.0"),)
