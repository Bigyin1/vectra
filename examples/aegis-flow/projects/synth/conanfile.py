from vectra_aegis_flow import inputs as build
from vectra_aegis_flow.physical import synthesize
from vectra_physical import Netlist

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "aegis-synth"
    version = "1.0"
    inputs = build.IMPLEMENTATION
    result = Netlist
    transform = staticmethod(synthesize)
