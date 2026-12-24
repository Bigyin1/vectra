from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.backend-scripts"
    types = ("scripts",)
    version = "1.0"
    outputs = "outputs.yaml"
