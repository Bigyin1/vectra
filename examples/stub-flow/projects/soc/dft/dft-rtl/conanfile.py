from vectra_stub_flow import HardMacro


class Recipe(HardMacro.DftInsertionRecipe):
    name = "demo-soc-dft-rtl"
    version = "1.0"
    upstream = ("demo-soc/1.0",)
