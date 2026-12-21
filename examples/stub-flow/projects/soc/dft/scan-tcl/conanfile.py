from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Netlist


class Recipe(HardMacro.ScanTclRecipe):
    name = "demo-soc--scan-tcl"
    version = "1.0"
    inputs = (Netlist("demo-soc--synth/1.0"),)
