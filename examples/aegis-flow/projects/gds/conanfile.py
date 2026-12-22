from vectra_aegis_flow.fabric import GeneratedRtl
from vectra_aegis_flow.physical import Pdk, Placement, StreamContext, Tapeout, Tile, stream

from vectra.api.recipes import Input, PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "aegis-gds"
    version = "1.0"
    inputs = (
        Input("aegis-fabric/1.0", GeneratedRtl, "build", pin=True),
        Input("demo-pdk/1.0", Pdk, "build", pin=True),
        Input("aegis-pnr/1.0", Placement, "build", inherit_pins=True),
        Input("aegis-tile-logic/1.0", Tile, "build", group="tiles", inherit_pins=True),
        Input("aegis-tile-bram/1.0", Tile, "build", group="tiles", inherit_pins=True),
        Input("aegis-tile-io/1.0", Tile, "build", group="tiles", inherit_pins=True),
    )
    result = Tapeout
    transform = Transformation(StreamContext, stream)
