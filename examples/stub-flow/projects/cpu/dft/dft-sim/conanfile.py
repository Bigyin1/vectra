from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import pnr


class Recipe(HardMacro.DftSimulationRecipe):
    name = "demo-cpu--dft-sim"
    version = "1.0"
    inputs = (pnr("demo-cpu--pnr/1.0"),)
