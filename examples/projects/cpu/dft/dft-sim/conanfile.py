from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.vectors"
    version = "1.0"
    outputs = "output.yaml"

    def requirements(self):
        self.requires("demo.cpu.be.result/3.0", visible=False)
