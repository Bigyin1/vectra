from vectra_stub_flow import HardMacro


class Recipe(HardMacro.DftSimulationRecipe):
    name = "demo-cpu-dft-sim"
    version = "1.0"
    upstream = ("demo-cpu-pnr/1.0",)
