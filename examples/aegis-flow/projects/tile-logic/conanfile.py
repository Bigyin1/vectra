from vectra_aegis_flow import inputs as build
from vectra_aegis_flow.physical import TileRecipe


class Recipe(TileRecipe):
    name = "aegis-tile-logic"
    version = "1.0"
    module = "LogicTile"
    inputs = build.IMPLEMENTATION
