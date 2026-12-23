from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Netlist, ScanTcl, build


class Recipe(HardMacro.PnRRecipe):
    name = "demo-soc--pnr"
    version = "1.0"
    inputs = (
        Netlist.own("1.0"),
        ScanTcl.own("1.0"),
        build.macro_pnr("demo-cpu/1.0"),
        build.memory("sram-256x32/1.0"),
        build.memory("sram-512x64/1.0"),
        build.technology("techlib/1.0"),
        build.scripts("backend-scripts/1.0"),
    )
    output_name = "demo-soc"
