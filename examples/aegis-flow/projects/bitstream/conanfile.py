from vectra_aegis_flow import inputs as build
from vectra_aegis_flow.fpga import Bitstream, DeviceContext, pack

from vectra.api.recipes import PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "blinky-bitstream"
    version = "1.0"
    inputs = (build.DEVICE, build.mapping("blinky-map/1.0"))
    result = Bitstream
    transform = Transformation(DeviceContext, pack)
