from vectra_stub_flow.recipes import HardMacroRecipe


class Recipe(HardMacroRecipe):
    name = "demo-soc"
    version = "1.0"
    requires_packages = (
        "demo-cpu/1.0",
        "stdlib/1.0",
        "irq-router/1.0",
        "sram-256x32/1.0",
        "sram-512x64/1.0",
        "techlib/1.0",
    )
