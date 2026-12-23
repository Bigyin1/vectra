from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.be.result"
    version = "3.0"
    requires = (
        "demo.soc.be.netlist/2.0",
        "demo.soc.dft.scan/1.2",
        "demo.techlib.tech.library/1.0",
        "demo.backend-scripts/1.0",
        "demo.cpu.be.result/3.0",
        "demo.sram-256x32.mem.result/1.0",
        "demo.sram-512x64.mem.result/1.0",
    )
    output_schema = "output.yaml"
