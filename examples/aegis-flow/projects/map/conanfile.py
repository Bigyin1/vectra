from vectra_aegis_flow.fpga import Design, DeviceContext, MappingDevice, MappingResult, map_design

from vectra.api.recipes import Input, PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "blinky-map"
    version = "1.0"
    inputs = (
        Input("aegis-fabric/1.0", MappingDevice, "build"),
        Input("blinky/1.0", Design, "build"),
    )
    result = MappingResult
    transform = Transformation(DeviceContext, map_design)
