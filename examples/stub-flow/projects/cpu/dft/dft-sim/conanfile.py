from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-cpu-dft-sim"
    version = "1.0"
    stage = HardMacro.DftSimulation
    requires = ("demo-cpu-pnr/1.0",)
