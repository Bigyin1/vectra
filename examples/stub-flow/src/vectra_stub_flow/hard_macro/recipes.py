"""Example flow conventions for macro RTL and generated packages."""

from vectra_rtl.recipes import RtlRecipe as BaseRtlRecipe


class RtlRecipe(BaseRtlRecipe):
    rtl_kind = "hard-macro"
