"""Primary and downstream Conan recipes for a hard macro."""

from enum import Enum

from vectra.api.recipes import RtlRecipe, StageRecipe
from vectra.api.records import ComponentKind

__all__ = [
    "DftInsertionRecipe",
    "DftSimulationRecipe",
    "PrimaryRecipe",
    "RouteRecipe",
    "ScanTclRecipe",
    "Stage",
    "SynthesisRecipe",
]


class Stage(str, Enum):
    """Logical stages, independent of Conan names and artifact roles."""

    RTL = "rtl"
    DFT_RTL = "dft-rtl"
    SYNTH = "synth"
    SCAN_TCL = "scan-tcl"
    ROUTE = "route"
    DFT_SIM = "dft-sim"


class PrimaryRecipe(RtlRecipe):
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
