from vectra_stub_flow.recipes import HardMacroRecipe


class Recipe(HardMacroRecipe):
    name = "demo-cpu"
    version = "1.0"
    requires_packages = ("stdlib/1.0",)
