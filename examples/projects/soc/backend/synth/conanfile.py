from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.be.netlist"
    version = "2.0"
    requires = (
        "demo.soc.dft.output/1.3",
        "demo.techlib.tech.library/1.0",
        "demo.backend-scripts/1.0",
        "demo.cpu.be.result/3.0",
        "demo.sram-256x32.mem.result/1.0",
        "demo.sram-512x64.mem.result/1.0",
    )
    output_schema = "output.yaml"
