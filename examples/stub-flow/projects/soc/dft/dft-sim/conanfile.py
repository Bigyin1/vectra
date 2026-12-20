from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-soc-dft-sim"
    version = "1.0"
    stage = HardMacro.DftSimulation
    upstream = ("demo-soc-pnr/1.0",)
