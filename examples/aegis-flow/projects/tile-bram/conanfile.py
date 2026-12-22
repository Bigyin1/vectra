from vectra_aegis_flow import inputs as build
from vectra_aegis_flow.physical import TileRecipe


class Recipe(TileRecipe):
    name = "aegis-tile-bram"
    version = "1.0"
    module = "BramTile"
    inputs = build.IMPLEMENTATION
