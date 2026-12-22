from vectra_aegis_flow.fabric import DeviceDescriptor
from vectra_aegis_flow.fpga import Design, DeviceContext, MappingResult, map_design

from vectra.api.recipes import Input, PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "blinky-map"
    version = "1.0"
    inputs = (
        Input("aegis-fabric/1.0", DeviceDescriptor, "build", pin=True),
        Input("blinky/1.0", Design, "build"),
    )
    result = MappingResult
    transform = Transformation(DeviceContext, map_design)
