"""A standalone SDC extension. It has no dependency on a particular flow."""

from typing import ClassVar

from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Artifact, Interface


class Constraints(Interface):
    id = "example.sdc"
    version = "1.0"
    sdc = Artifact("constraints.sdc")


class ConstraintsRecipe(PackageRecipe):
    result = Constraints
    artifacts: ClassVar[dict[str, str]] = {Constraints.sdc.role: "design.sdc"}


def constraints(ref: str) -> Input:
    """Supply a private build input for tools that consume SDC."""
    return Input(ref, Constraints, "build")
