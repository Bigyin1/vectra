from vectra_stub_flow import HardMacro


class Recipe(HardMacro.SynthesisRecipe):
    name = "demo-soc-synth"
    version = "1.0"
    upstream = ("demo-soc-dft-rtl/1.0",)
    requires = (
        "demo-cpu-pnr/1.0",
        "sram-256x32/1.0",
        "sram-512x64/1.0",
        "techlib/1.0",
        "backend-scripts/1.0",
    )
