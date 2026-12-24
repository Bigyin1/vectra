from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.vectors"
    pkg_types = ("vectors",)
    version = "1.0"
    outputs = "outputs.yaml"

    def requirements(self):
        self.build_input("demo.soc.be.result/3.0")
