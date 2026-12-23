from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.scan"
    version = "1.2"
    outputs = "output.yaml"

    def requirements(self):
        self.requires("demo.cpu.be.netlist/2.0", visible=False)
