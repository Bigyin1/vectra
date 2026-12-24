from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.scan"
    pkg_types = ("scan-tcl",)
    version = "1.2"
    outputs = "outputs.yaml"

    def requirements(self):
        self.build_input("demo.cpu.be.netlist/2.0")
