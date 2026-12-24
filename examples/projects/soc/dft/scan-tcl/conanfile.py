from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.scan"
    types = ("scan-tcl",)
    version = "1.2"
    outputs = "output.yaml"

    def requirements(self):
        self.build_input("demo.soc.be.netlist/2.0")
