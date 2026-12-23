from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.be.netlist"
    version = "2.0"
    requires = (
        "demo.cpu.dft.output/1.3",
        "demo.techlib.tech.library/1.0",
        "demo.backend-scripts/1.0",
    )
    output_schema = "output.yaml"
