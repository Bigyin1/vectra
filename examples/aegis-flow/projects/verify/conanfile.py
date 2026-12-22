from vectra_aegis_flow.fabric import GeneratedRtl
from vectra_aegis_flow.fpga import verify
from vectra_aegis_flow.stubs import Report

from vectra.api.recipes import Input, PackageRecipe, Transformation
from vectra.api.runtime import Context


class Recipe(PackageRecipe):
    name = "aegis-verify"
    version = "1.0"
    inputs = (Input("aegis-fabric/1.0", GeneratedRtl, "build"),)
    result = Report
    transform = Transformation(Context, verify)
