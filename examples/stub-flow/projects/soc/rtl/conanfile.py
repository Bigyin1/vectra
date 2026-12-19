from vectra_stub_flow import HardMacro


class Recipe(HardMacro.PrimaryRecipe):
    name = "demo-soc"
    version = "1.0"
    component_results = {"demo-cpu": {HardMacro.PnRWithScan: "latest"}}
    requires_packages = (
        "demo-cpu/1.0",
        "stdlib/1.0",
        "irq-router/1.0",
        "sram-256x32/1.0",
        "sram-512x64/1.0",
        "techlib/1.0",
    )
