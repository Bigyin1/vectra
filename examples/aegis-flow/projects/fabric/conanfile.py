from typing import ClassVar

from vectra_aegis_flow.fabric import FabricRecipe


class Recipe(FabricRecipe):
    name = "aegis-fabric"
    version = "1.0"
    options: ClassVar[dict[str, list[str] | list[bool]]] = {
        "variant": ["small", "large"],
        "config_clk": [True, False],
    }
    default_options: ClassVar[dict[str, str | bool]] = {"variant": "small", "config_clk": False}
