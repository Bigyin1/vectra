from collections.abc import Mapping
from typing import ClassVar

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.scan"
    stage = "scan-tcl"
    upstream: ClassVar[Mapping[str, str]] = {
        "synth": "demo.soc.be.netlist/1.0",
    }
