from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import rtl


class Recipe(HardMacro.DftInsertionRecipe):
    name = "demo-cpu--dft-rtl"
    version = "1.1"
    inputs = (rtl("demo-cpu--rtl/1.0"),)
