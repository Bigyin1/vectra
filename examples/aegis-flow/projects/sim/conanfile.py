from vectra_aegis_flow.fabric import DeviceDescriptor
from vectra_aegis_flow.fpga import Bitstream, DeviceContext, simulate
from vectra_aegis_flow.stubs import Report

from vectra.api.recipes import Input, PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "blinky-sim"
    version = "1.0"
    inputs = (
        Input("aegis-fabric/1.0", DeviceDescriptor, "build", pin=True),
        Input("blinky-bitstream/1.0", Bitstream, "build", inherit_pins=True),
    )
    result = Report
    transform = Transformation(DeviceContext, simulate)
