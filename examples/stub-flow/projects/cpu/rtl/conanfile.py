from vectra_stub_flow import HardMacro


class Recipe(HardMacro.PrimaryRecipe):
    name = "demo-cpu"
    version = "1.0"
    requires_packages = ("stdlib/1.0",)
