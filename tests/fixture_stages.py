"""Example typed resource for integration tests."""

from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Package


class IdentityPackage(Package):
    schema_id = "test.identity"
    schema_version = "1.0"


class IdentityRecipe(PackageRecipe):
    result = IdentityPackage
