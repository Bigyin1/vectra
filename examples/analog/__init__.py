"""An independent vendor format and its adapter for a consumer's RTL flow."""

from typing import ClassVar

from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Artifact, Interface


class BehavioralModel(Interface):
    id = "example.analog.behavioral"
    version = "1.0"
    model = Artifact("behavioral-model")


class Spice(Interface):
    id = "example.analog.spice"
    version = "1.0"
    circuit = Artifact("spice-netlist")


class PllRecipe(PackageRecipe):
    result = (BehavioralModel, Spice)
    artifacts: ClassVar[dict[str, str]] = {"models/pll.sv": "pll.sv", "spice/pll.sp": "pll.sp"}
    artifact_roles: ClassVar[dict[str, str]] = {
        "behavioral-model": "models/pll.sv",
        "spice-netlist": "spice/pll.sp",
    }
