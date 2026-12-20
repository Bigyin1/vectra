from vectra_stub_flow import HardMacro


class Recipe(HardMacro.DftSimulationRecipe):
    name = "demo-soc-dft-sim"
    version = "1.0"
    upstream = ("demo-soc-pnr/1.0",)
