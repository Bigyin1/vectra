from vectra_stub_flow import HardMacro


class Recipe(HardMacro.PnRRecipe):
    name = "demo-soc-pnr"
    version = "1.0"
    upstream = (
        "demo-soc-synth/1.0",
        "demo-soc-scan-tcl/1.0",
    )
    requires = (
        "demo-cpu-pnr/1.0",
        "sram-256x32/1.0",
        "sram-512x64/1.0",
        "techlib/1.0",
        "backend-scripts/1.0",
    )
    output_name = "demo-soc"
