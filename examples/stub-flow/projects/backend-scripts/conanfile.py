from typing import ClassVar

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "backend-scripts"
    version = "1.0"
    artifacts: ClassVar[dict[str, str]] = {"common.tcl": "common.tcl"}
