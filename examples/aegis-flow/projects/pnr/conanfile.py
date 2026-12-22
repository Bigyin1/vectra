from vectra_aegis_flow.fabric import fabric
from vectra_aegis_flow.physical import AssemblyContext, Pdk, Placement, Tile, place
from vectra_physical import Netlist, RoutedDesign

from vectra.api.recipes import Input, PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "aegis-pnr"
    version = "1.0"
    inputs = (
        fabric("aegis-fabric/1.0"),
        Input("demo-pdk/1.0", Pdk, "build"),
        Input("aegis-synth/1.0", Netlist, "build"),
        Input("aegis-tile-logic/1.0", Tile, "build"),
        Input("aegis-tile-bram/1.0", Tile, "build"),
        Input("aegis-tile-io/1.0", Tile, "build"),
    )
    result = (Placement, RoutedDesign)
    transform = Transformation(AssemblyContext, place)
