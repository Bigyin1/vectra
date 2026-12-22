from vectra_aegis_flow.fabric import DeviceDescriptor
from vectra_aegis_flow.fpga import Bitstream, DeviceContext, MappingResult, pack

from vectra.api.recipes import Input, PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "blinky-bitstream"
    version = "1.0"
    inputs = (
        Input("aegis-fabric/1.0", DeviceDescriptor, "build", pin=True),
        Input("blinky-map/1.0", MappingResult, "build", inherit_pins=True),
    )
    result = Bitstream
    transform = Transformation(DeviceContext, pack)
