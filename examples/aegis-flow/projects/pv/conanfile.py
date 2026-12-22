from vectra_aegis_flow import inputs as build
from vectra_aegis_flow.physical import VerificationContext, verify
from vectra_aegis_flow.stubs import Report

from vectra.api.recipes import PackageRecipe, Transformation


class Recipe(PackageRecipe):
    name = "aegis-pv"
    version = "1.0"
    inputs = (build.tapeout("aegis-gds/1.0"), build.PDK)
    result = Report
    transform = Transformation(VerificationContext, verify)
