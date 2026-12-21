from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Netlist, ScanTcl


class Recipe(HardMacro.PnRRecipe):
    name = "demo-cpu--pnr"
    version = "3.2"
    inputs = (
        Netlist("demo-cpu--synth/2.1"),
        ScanTcl("demo-cpu--scan-tcl/1.2"),
    )
    output_name = "demo-cpu"
