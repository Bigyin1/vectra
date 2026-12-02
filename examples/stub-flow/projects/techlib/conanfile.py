from vectra_stub_flow.component_recipes import TechnologyLibraryRecipe


class Recipe(TechnologyLibraryRecipe):
    name = "demo.techlib.tech.library"
    version = "1.0"
    rtl_models = ("stdcells.sv",)
