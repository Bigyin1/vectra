from vectra_stub_flow import HardMacro


class Recipe(HardMacro.DftInsertionRecipe):
    name = "demo-cpu-dft-rtl"
    version = "1.1"
    upstream = ("demo-cpu/1.0",)
