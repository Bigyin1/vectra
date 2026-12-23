from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.vectors"
    version = "1.0"
    outputs = "output.yaml"

    def requirements(self):
        self.requires("demo.soc.be.result/3.0", visible=False)
