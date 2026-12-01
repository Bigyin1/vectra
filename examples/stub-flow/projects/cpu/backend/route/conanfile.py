from collections.abc import Mapping
from typing import ClassVar

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.be.lib-lef"
    stage = "route"
    upstream: ClassVar[Mapping[str, str]] = {
        "synth": "demo.cpu.be.netlist/1.0",
        "scan-tcl": "demo.cpu.dft.scan/1.0",
    }
