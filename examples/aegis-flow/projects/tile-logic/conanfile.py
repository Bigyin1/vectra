from vectra_aegis_flow.fabric import GeneratedRtl
from vectra_aegis_flow.physical import Pdk, TileRecipe

from vectra.api.recipes import Input


class Recipe(TileRecipe):
    name = "aegis-tile-logic"
    version = "1.0"
    module = "LogicTile"
    inputs = (
        Input("aegis-fabric/1.0", GeneratedRtl, "build", pin=True),
        Input("demo-pdk/1.0", Pdk, "build", pin=True),
    )
