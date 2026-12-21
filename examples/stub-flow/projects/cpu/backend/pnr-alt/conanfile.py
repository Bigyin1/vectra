from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import netlist, scan_tcl


class Recipe(HardMacro.PnRRecipe):
    name = "demo-cpu--pnr"
    version = "3.2"
    inputs = (
        netlist("demo-cpu--synth/2.1"),
        scan_tcl("demo-cpu--scan-tcl/1.2"),
    )
    output_name = "demo-cpu"
