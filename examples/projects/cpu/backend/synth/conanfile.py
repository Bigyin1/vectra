from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.be.netlist"
    pkg_types = ("netlist",)
    version = "2.0"
    outputs = "outputs.yaml"

    def requirements(self):
        self.build_input("demo.cpu.dft.output/1.3")
        self.build_input("demo.techlib.tech.library/1.0")
        self.build_input("demo.backend-scripts/1.0")
