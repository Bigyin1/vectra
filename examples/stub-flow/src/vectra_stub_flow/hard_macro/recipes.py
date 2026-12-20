"""Example flow conventions for macro RTL and generated packages."""

from vectra_rtl.recipes import RtlRecipe as BaseRtlRecipe

from vectra.api.recipes import PackageRecipe


class RtlRecipe(BaseRtlRecipe):
    rtl_kind = "hard-macro"


class GeneratedRecipe(PackageRecipe):
    track_sources = True
