from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-soc-pnr"
    version = "1.0"
    stage = HardMacro.PnR
    requires = (
        "demo-soc-synth/1.0",
        "demo-soc-scan-tcl/1.0",
        "demo-cpu-pnr/1.0",
        "sram-256x32/1.0",
        "sram-512x64/1.0",
        "techlib/1.0",
        "backend-scripts/1.0",
    )
    output_name = "demo-soc"
