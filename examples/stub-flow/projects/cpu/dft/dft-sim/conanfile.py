from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import PnR


class Recipe(HardMacro.DftSimulationRecipe):
    name = "demo-cpu--dft-sim"
    version = "1.0"
    inputs = (PnR.own("1.0"),)
