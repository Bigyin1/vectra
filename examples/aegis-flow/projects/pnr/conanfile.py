from vectra_aegis_flow.fabric import GeneratedRtl
from vectra_aegis_flow.physical import AssemblyContext, Pdk, Placement, Tile, place
from vectra_physical import Netlist, RoutedDesign

from vectra.api.recipes import Input, PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "aegis-pnr"
    version = "1.0"
    inputs = (
        Input("aegis-fabric/1.0", GeneratedRtl, "build", pin=True),
        Input("demo-pdk/1.0", Pdk, "build", pin=True),
        Input("aegis-synth/1.0", Netlist, "build", inherit_pins=True),
        Input("aegis-tile-logic/1.0", Tile, "build", group="tiles", inherit_pins=True),
        Input("aegis-tile-bram/1.0", Tile, "build", group="tiles", inherit_pins=True),
        Input("aegis-tile-io/1.0", Tile, "build", group="tiles", inherit_pins=True),
    )
    result = (Placement, RoutedDesign)
    transform = Transformation(AssemblyContext, place)
