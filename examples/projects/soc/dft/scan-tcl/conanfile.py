from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.scan"
    version = "1.2"
    outputs = "output.yaml"

    def requirements(self):
        self.requires("demo.soc.be.netlist/2.0", visible=False)
