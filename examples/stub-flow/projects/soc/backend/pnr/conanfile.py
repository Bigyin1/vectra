from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Memory, TclScripts, TechLib, netlist, pnr, scan_tcl


class Recipe(HardMacro.PnRRecipe):
    name = "demo-soc--pnr"
    version = "1.0"
    inputs = (
        netlist("demo-soc--synth/1.0"),
        scan_tcl("demo-soc--scan-tcl/1.0"),
        pnr("demo-cpu--pnr/1.0", pin=True),
        Memory("sram-256x32/1.0"),
        Memory("sram-512x64/1.0"),
        TechLib("techlib/1.0"),
        TclScripts("backend-scripts/1.0"),
    )
    output_name = "demo-soc"
