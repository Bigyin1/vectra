from vectra_aegis_flow import inputs as build
from vectra_aegis_flow.physical import AssemblyContext, Placement, place
from vectra_physical import RoutedDesign

from vectra.api.recipes import PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "aegis-pnr"
    version = "1.0"
    inputs = (*build.IMPLEMENTATION, build.netlist("aegis-synth/1.0"), *build.TILES)
    result = (Placement, RoutedDesign)
    transform = Transformation(AssemblyContext, place)
