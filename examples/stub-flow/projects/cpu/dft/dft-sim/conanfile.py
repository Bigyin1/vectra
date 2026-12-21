from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import PnR


class Recipe(HardMacro.DftSimulationRecipe):
    name = "demo-cpu--dft-sim"
    version = "1.0"
    inputs = (PnR("demo-cpu--pnr/1.0"),)
