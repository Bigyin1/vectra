from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import netlist


class Recipe(HardMacro.ScanTclRecipe):
    name = "demo-cpu--scan-tcl"
    version = "1.2"
    inputs = (netlist("demo-cpu--synth/2.1"),)
