from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.output"
    version = "1.3"
    requires = ("demo.cpu/1.0",)
    output_schema = "output.yaml"
