from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.be.netlist"
    pkg_types = ("netlist",)
    version = "2.0"
    outputs = "outputs.yaml"

    def requirements(self):
        self.build_input("demo.soc.dft.output/1.3")
        self.build_input("demo.techlib.tech.library/1.0")
        self.build_input("demo.backend-scripts/1.0")
        self.build_input("demo.cpu.be.result/3.0")
        self.build_input("demo.sram-256x32.mem.result/1.0")
        self.build_input("demo.sram-512x64.mem.result/1.0")
