from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.vectors"
    version = "1.0"
    requires = ("demo.cpu.be.result/3.0",)
    output_schema = "output.yaml"
