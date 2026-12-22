from vectra_aegis_flow import inputs as build
from vectra_aegis_flow.physical import StreamContext, Tapeout, stream

from vectra.api.recipes import PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "aegis-gds"
    version = "1.0"
    inputs = (build.PDK, build.placement("aegis-pnr/1.0"), *build.TILES)
    result = Tapeout
    transform = Transformation(StreamContext, stream)
