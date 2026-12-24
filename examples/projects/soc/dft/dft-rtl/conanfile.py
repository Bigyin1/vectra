from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.output"
    pkg_types = ("dft-rtl",)
    version = "1.3"
    outputs = "outputs.yaml"

    def requirements(self):
        self.build_input("demo.soc/1.0")
