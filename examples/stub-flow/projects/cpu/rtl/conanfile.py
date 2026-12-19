from vectra_stub_flow import HardMacro


class Recipe(HardMacro.RtlRecipe):
    name = "demo-cpu"
    version = "1.0"
    requires_packages = ("stdlib/1.0",)
