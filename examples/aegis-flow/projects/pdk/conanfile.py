from typing import ClassVar

from vectra_aegis_flow.physical import Pdk

from vectra.api.recipes import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo-pdk"
    version = "1.0"
    result = Pdk
    artifact_roles: ClassVar[dict[str, str]] = {
        "tech_lef": "tech.lef",
        "liberty": "standard.lib",
        "cells": "cells.gds",
        "rules": "checks.drc",
    }
    artifacts: ClassVar[dict[str, str]] = {name: name for name in artifact_roles.values()}
