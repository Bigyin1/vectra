from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import netlist


class Recipe(HardMacro.PnRRecipe):
    name = "demo-cpu--pnr"
    version = "4.0"
    inputs = (netlist("demo-cpu--synth/4.0"),)
    output_name = "demo-cpu"
