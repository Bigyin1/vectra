from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.be.netlist"
    version = "2.0"
    outputs = "output.yaml"

    def requirements(self):
        self.requires("demo.cpu.dft.output/1.3", visible=False)
        self.requires("demo.techlib.tech.library/1.0", visible=False)
        self.requires("demo.backend-scripts/1.0", visible=False)
