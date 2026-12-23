from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.backend-scripts"
    version = "1.0"
    output_schema = "output.yaml"
