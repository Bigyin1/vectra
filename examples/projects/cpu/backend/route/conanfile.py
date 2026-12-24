from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.be.result"
    pkg_types = ("pnr",)
    version = "3.0"
    outputs = "outputs.yaml"

    def requirements(self):
        self.build_input("demo.cpu.be.netlist/2.0")
        self.build_input("demo.cpu.dft.scan/1.2")
        self.build_input("demo.techlib.tech.library/1.0")
        self.build_input("demo.backend-scripts/1.0")
