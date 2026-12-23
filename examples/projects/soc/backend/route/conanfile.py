from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.be.result"
    version = "3.0"
    outputs = "output.yaml"

    def requirements(self):
        self.requires("demo.soc.be.netlist/2.0", visible=False)
        self.requires("demo.soc.dft.scan/1.2", visible=False)
        self.requires("demo.techlib.tech.library/1.0", visible=False)
        self.requires("demo.backend-scripts/1.0", visible=False)
        self.requires("demo.cpu.be.result/3.0", visible=False)
        self.requires("demo.sram-256x32.mem.result/1.0", visible=False)
        self.requires("demo.sram-512x64.mem.result/1.0", visible=False)
