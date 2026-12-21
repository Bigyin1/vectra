from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import netlist, scan_tcl


class Recipe(HardMacro.PnRRecipe):
    name = "demo-cpu--pnr"
    version = "1.0"
    inputs = (
        netlist("demo-cpu--synth/1.0"),
        scan_tcl("demo-cpu--scan-tcl/1.0"),
    )
    output_name = "demo-cpu"
