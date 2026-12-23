from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.be.result"
    version = "3.0"
    outputs = "output.yaml"

    def requirements(self):
        self.requires("demo.cpu.be.netlist/2.0", visible=False)
        self.requires("demo.cpu.dft.scan/1.2", visible=False)
        self.requires("demo.techlib.tech.library/1.0", visible=False)
        self.requires("demo.backend-scripts/1.0", visible=False)
