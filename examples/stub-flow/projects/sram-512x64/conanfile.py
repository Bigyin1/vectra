from vectra_stub_flow.component_recipes import CompiledMemoryRecipe


class Recipe(CompiledMemoryRecipe):
    name = "demo.sram-512x64.mem.result"
    version = "1.0"
    top = "sram_512x64"
    rtl_models = ("sram_512x64.sv",)
    requires_packages = ("demo.techlib.tech.library/1.0",)
