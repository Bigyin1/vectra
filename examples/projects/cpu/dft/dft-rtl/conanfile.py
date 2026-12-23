from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.output"
    version = "1.3"
    outputs = "output.yaml"

    def requirements(self):
        self.requires("demo.cpu/1.0", visible=False)
