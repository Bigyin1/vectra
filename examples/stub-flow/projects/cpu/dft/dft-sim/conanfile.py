from collections.abc import Mapping
from typing import ClassVar

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.vectors"
    stage = "dft-sim"
    upstream: ClassVar[Mapping[str, str]] = {
        "route": "demo.cpu.be.lib-lef/1.0",
    }
