from vectra_aegis_flow import inputs as build
from vectra_aegis_flow.fpga import MappingResult, map_design

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "blinky-map"
    version = "1.0"
    inputs = (build.MAPPING_DEVICE, build.design("blinky/1.0"))
    result = MappingResult
    transform = staticmethod(map_design)
