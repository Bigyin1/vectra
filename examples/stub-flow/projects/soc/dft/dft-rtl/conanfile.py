from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Rtl


class Recipe(HardMacro.DftInsertionRecipe):
    name = "demo-soc--dft-rtl"
    version = "1.0"
    inputs = (Rtl("demo-soc--rtl/1.0"),)
