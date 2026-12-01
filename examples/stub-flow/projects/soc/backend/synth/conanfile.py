from collections.abc import Mapping
from typing import ClassVar

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.be.netlist"
    stage = "synth"
    upstream: ClassVar[Mapping[str, str]] = {
        "dft-rtl": "demo.soc.dft.output/1.0",
    }
