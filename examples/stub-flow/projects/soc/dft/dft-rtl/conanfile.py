from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import rtl


class Recipe(HardMacro.DftInsertionRecipe):
    name = "demo-soc--dft-rtl"
    version = "1.0"
    inputs = (rtl("demo-soc--rtl/1.0"),)
