from vectra_aegis_flow.fabric import GeneratedRtl
from vectra_aegis_flow.physical import Pdk, PhysicalContext, synthesize
from vectra_physical import Netlist

from vectra.api.recipes import Input, PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "aegis-synth"
    version = "1.0"
    inputs = (
        Input("aegis-fabric/1.0", GeneratedRtl, "build", pin=True),
        Input("demo-pdk/1.0", Pdk, "build", pin=True),
    )
    result = Netlist
    transform = Transformation(PhysicalContext, synthesize)
