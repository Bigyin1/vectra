from collections.abc import Mapping
from typing import ClassVar

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.scan"
    stage = "scan-tcl"
    upstream: ClassVar[Mapping[str, str]] = {
        "synth": "demo.cpu.be.netlist/1.0",
    }
