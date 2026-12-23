from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Netlist


class Recipe(HardMacro.ScanTclRecipe):
    name = "demo-cpu--scan-tcl"
    version = "1.0"
    inputs = (Netlist.own("1.0"),)
