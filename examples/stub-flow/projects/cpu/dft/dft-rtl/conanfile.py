from collections.abc import Mapping
from typing import ClassVar

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.dft.output"
    stage = "dft-rtl"
    upstream: ClassVar[Mapping[str, str]] = {
        "rtl": "demo.cpu/1.0",
    }
