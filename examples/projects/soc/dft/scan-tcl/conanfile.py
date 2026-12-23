from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.scan"
    version = "1.2"
    requires = ("demo.soc.be.netlist/2.0",)
    output_schema = "output.yaml"
