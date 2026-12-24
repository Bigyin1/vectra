from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.backend-scripts"
    pkg_types = ("scripts",)
    version = "1.0"
    outputs = "outputs.yaml"
