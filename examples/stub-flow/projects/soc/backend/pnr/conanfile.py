from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import MacroPnR, Memory, Netlist, ScanTcl, TclScripts, TechLib


class Recipe(HardMacro.PnRRecipe):
    name = "demo-soc--pnr"
    version = "1.0"
    inputs = (
        Netlist.own("1.0"),
        ScanTcl.own("1.0"),
        MacroPnR("demo-cpu/1.0"),
        Memory("sram-256x32/1.0"),
        Memory("sram-512x64/1.0"),
        TechLib("techlib/1.0"),
        TclScripts("backend-scripts/1.0"),
    )
    output_name = "demo-soc"
