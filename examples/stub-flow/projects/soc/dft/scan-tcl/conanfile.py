from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import netlist


class Recipe(HardMacro.ScanTclRecipe):
    name = "demo-soc--scan-tcl"
    version = "1.0"
    inputs = (netlist("demo-soc--synth/1.0"),)
