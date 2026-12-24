from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.output"
    types = ("dft-rtl",)
    version = "1.3"
    outputs = "outputs.yaml"

    def requirements(self):
        self.build_input("demo.cpu/1.0")
