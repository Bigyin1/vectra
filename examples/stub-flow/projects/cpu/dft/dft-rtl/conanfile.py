from vectra_stub_flow import HardMacro


class Recipe(HardMacro.DftInsertionRecipe):
    name = "demo-cpu-dft-rtl"
    version = "1.0"
    upstream = ("demo-cpu/1.0",)
