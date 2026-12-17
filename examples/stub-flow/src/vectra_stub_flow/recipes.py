"""The stub flow binds Vectra recipes to its own stage identifiers."""

from vectra.api.recipes import RtlRecipe, StageRecipe
from vectra.api.records import ComponentKind

from .packages import Stage


class HardMacroRecipe(RtlRecipe):
    component_kind = ComponentKind.HARD_MACRO


class ToolRecipe(StageRecipe):
    primary_stage = Stage.RTL
    track_sources = True


class SynthesisRecipe(ToolRecipe):
    stage = Stage.SYNTH


class ScanTclRecipe(ToolRecipe):
    stage = Stage.SCAN_TCL


class DftInsertionRecipe(ToolRecipe):
    stage = Stage.DFT_RTL


class RouteRecipe(ToolRecipe):
    stage = Stage.ROUTE


class DftSimulationRecipe(ToolRecipe):
    stage = Stage.DFT_SIM
