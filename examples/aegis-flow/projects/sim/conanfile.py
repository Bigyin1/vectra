from vectra_aegis_flow import inputs as build
from vectra_aegis_flow.fpga import DeviceContext, simulate
from vectra_aegis_flow.stubs import Report

from vectra.api.recipes import PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "blinky-sim"
    version = "1.0"
    inputs = (build.DEVICE, build.bitstream("blinky-bitstream/1.0"))
    result = Report
    transform = Transformation(DeviceContext, simulate)
