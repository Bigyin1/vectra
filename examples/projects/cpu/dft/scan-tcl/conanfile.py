from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.scan"
    version = "1.2"
    requires = ("demo.cpu.be.netlist/2.0",)
    output_schema = "output.yaml"
