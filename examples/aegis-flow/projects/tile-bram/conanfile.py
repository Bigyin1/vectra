from vectra_aegis_flow.fabric import fabric
from vectra_aegis_flow.physical import Pdk, TileRecipe

from vectra.api.recipes import Input


class Recipe(TileRecipe):
    name = "aegis-tile-bram"
    version = "1.0"
    module = "BramTile"
    inputs = (
        fabric("aegis-fabric/1.0"),
        Input("demo-pdk/1.0", Pdk, "build", pin=True),
    )
