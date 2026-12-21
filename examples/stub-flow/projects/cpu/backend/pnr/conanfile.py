from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Netlist, ScanTcl


class Recipe(HardMacro.PnRRecipe):
    name = "demo-cpu--pnr"
    version = "1.0"
    inputs = (
        Netlist("demo-cpu--synth/1.0"),
        ScanTcl("demo-cpu--scan-tcl/1.0"),
    )
    output_name = "demo-cpu"
