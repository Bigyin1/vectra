from collections.abc import Mapping
from typing import ClassVar

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.be.netlist"
    stage = "synth"
    upstream: ClassVar[Mapping[str, str]] = {
        "dft-rtl": "demo.cpu.dft.output/1.0",
    }
