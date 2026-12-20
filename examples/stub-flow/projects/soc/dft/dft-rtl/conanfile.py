from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-soc-dft-rtl"
    version = "1.0"
    stage = HardMacro.DftInsertion
    upstream = ("demo-soc/1.0",)
