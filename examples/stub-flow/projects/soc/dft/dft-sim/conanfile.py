from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import pnr


class Recipe(HardMacro.DftSimulationRecipe):
    name = "demo-soc--dft-sim"
    version = "1.0"
    inputs = (pnr("demo-soc--pnr/1.0"),)
