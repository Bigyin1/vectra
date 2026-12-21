"""Example typed resource for integration tests."""

from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Interface


class IdentityPackage(Interface):
    id = "test.identity"
    version = "1.0"


class IdentityRecipe(PackageRecipe):
    result = IdentityPackage
