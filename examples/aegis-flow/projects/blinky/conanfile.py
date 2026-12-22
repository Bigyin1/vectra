from typing import ClassVar

from vectra_aegis_flow.fpga import Design

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "blinky"
    version = "1.0"
    result = Design
    artifact_roles: ClassVar[dict[str, str]] = {"rtl": "blinky.sv", "constraints": "blinky.pcf"}
    artifacts: ClassVar[dict[str, str]] = {name: name for name in artifact_roles.values()}
