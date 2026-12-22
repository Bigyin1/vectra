from vectra_aegis_flow.physical import Pdk, PhysicalContext, Tapeout, verify
from vectra_aegis_flow.stubs import Report

from vectra.api.recipes import Input, PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "aegis-pv"
    version = "1.0"
    inputs = (
        Input("aegis-gds/1.0", Tapeout, "build", inherit_pins=True),
        Input("demo-pdk/1.0", Pdk, "build", pin=True),
    )
    result = Report
    transform = Transformation(PhysicalContext, verify)
