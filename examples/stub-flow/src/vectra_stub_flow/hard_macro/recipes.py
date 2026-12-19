"""Bind the flow's primary and downstream recipes to one component."""

from vectra_rtl.recipes import RTL
from vectra_rtl.recipes import RtlRecipe as BaseRtlRecipe

from vectra.api.recipes import Component
from vectra.api.recipes import StageRecipe as BaseStageRecipe

from ..be.stages import PnR

component = Component(primary=RTL, final=PnR)


class RtlRecipe(BaseRtlRecipe):
    component_type = component
    component_kind = "hard-macro"


class StageRecipe(BaseStageRecipe):
    component_type = component
    track_sources = True
