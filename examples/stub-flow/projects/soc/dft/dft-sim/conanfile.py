from collections.abc import Mapping
from typing import ClassVar

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.soc.dft.vectors"
    stage = "dft-sim"
    upstream: ClassVar[Mapping[str, str]] = {
        "route": "demo.soc.be.lib-lef/1.0",
    }
