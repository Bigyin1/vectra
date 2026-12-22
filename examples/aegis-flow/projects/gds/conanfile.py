from vectra_aegis_flow.physical import Pdk, Placement, StreamContext, Tapeout, Tile, stream

from vectra.api.recipes import Input, PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "aegis-gds"
    version = "1.0"
    inputs = (
        Input("demo-pdk/1.0", Pdk, "build"),
        Input("aegis-pnr/1.0", Placement, "build"),
        Input("aegis-tile-logic/1.0", Tile, "build"),
        Input("aegis-tile-bram/1.0", Tile, "build"),
        Input("aegis-tile-io/1.0", Tile, "build"),
    )
    result = Tapeout
    transform = Transformation(StreamContext, stream)
