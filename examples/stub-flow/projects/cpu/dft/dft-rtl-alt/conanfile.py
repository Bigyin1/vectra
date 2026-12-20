from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-cpu-dft-rtl"
    version = "1.1"
    stage = HardMacro.DftInsertion
    upstream = ("demo-cpu/1.0",)
