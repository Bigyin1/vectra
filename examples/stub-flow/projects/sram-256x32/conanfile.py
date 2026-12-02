from vectra_stub_flow.component_recipes import CompiledMemoryRecipe


class Recipe(CompiledMemoryRecipe):
    name = "demo.sram-256x32.mem.result"
    version = "1.0"
    top = "sram_256x32"
    rtl_models = ("sram_256x32.sv",)
    requires_packages = ("demo.techlib.tech.library/1.0",)
