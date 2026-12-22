from vectra_aegis_flow import inputs as build
from vectra_aegis_flow.fpga import verify
from vectra_aegis_flow.stubs import Report

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "aegis-verify"
    version = "1.0"
    inputs = (build.RTL,)
    result = Report
    transform = staticmethod(verify)
