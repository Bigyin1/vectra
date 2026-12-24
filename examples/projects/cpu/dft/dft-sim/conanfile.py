from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.vectors"
    pkg_types = ("vectors",)
    version = "1.0"
    outputs = "outputs.yaml"

    def requirements(self):
        self.build_input("demo.cpu.be.result/3.0")
