from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.output"
    version = "1.3"
    requires = ("demo.soc/1.0",)
    output_schema = "output.yaml"
