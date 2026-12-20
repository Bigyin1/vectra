"""Example typed resource for integration tests."""

from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Package, Stage, StageContext


class IdentityPackage(Package):
    schema_version = "1.0"


class IdentityRecipe(PackageRecipe):
    stage = Stage("identity", IdentityPackage, StageContext)
