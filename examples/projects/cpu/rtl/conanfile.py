from vectra.api import ComponentKind, RtlRecipe


class Recipe(RtlRecipe):
    name = "demo.cpu"
    version = "1.0"
    component_kind = ComponentKind.HARD_MACRO
    requires = ("demo.stdlib/1.0",)
