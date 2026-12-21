from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Rtl


class Recipe(HardMacro.DftInsertionRecipe):
    name = "demo-cpu--dft-rtl"
    version = "1.0"
    inputs = (Rtl("demo-cpu--rtl/1.0"),)
