from vectra_stub_flow import HardMacro


class Recipe(HardMacro.SynthesisRecipe):
    component = "demo-soc"
    upstream = {HardMacro.DftInsertion: "1.0"}
    requires_packages = ("backend-scripts/1.0",)
