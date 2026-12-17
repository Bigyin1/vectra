"""Primary and downstream Conan recipes for a hard macro."""

from vectra.api.recipes import RtlRecipe, StageRecipe, one_of
from vectra.api.records import ComponentKind

from .be.packages import BackendResultPackage, NetlistPackage
from .dft.packages import DftRtlPackage, DftSimulationPackage, ScanTclPackage
from .stages import Stage

__all__ = [
    "DftInsertionRecipe",
    "DftSimulationRecipe",
    "PrimaryRecipe",
    "RouteRecipe",
    "ScanTclRecipe",
    "Stage",
    "SynthesisRecipe",
]


class PrimaryRecipe(RtlRecipe):
    component_kind = ComponentKind.HARD_MACRO
    final_stage = Stage.ROUTE

    @classmethod
    def stage_recipes(cls) -> tuple[type[StageRecipe], ...]:
        return (
            DftInsertionRecipe,
            SynthesisRecipe,
            ScanTclRecipe,
            RouteRecipe,
            DftSimulationRecipe,
        )


class ToolRecipe(StageRecipe):
    primary_stage = Stage.RTL
    track_sources = True


class DftInsertionRecipe(ToolRecipe):
    stage = Stage.DFT_RTL
    inputs = (PrimaryRecipe,)
    result = DftRtlPackage


class SynthesisRecipe(ToolRecipe):
    stage = Stage.SYNTH
    inputs = (one_of(PrimaryRecipe, DftInsertionRecipe),)
    result = NetlistPackage


class ScanTclRecipe(ToolRecipe):
    stage = Stage.SCAN_TCL
    inputs = (SynthesisRecipe,)
    result = ScanTclPackage


class RouteRecipe(ToolRecipe):
    stage = Stage.ROUTE
    inputs = (SynthesisRecipe, ScanTclRecipe)
    result = BackendResultPackage


class DftSimulationRecipe(ToolRecipe):
    stage = Stage.DFT_SIM
    inputs = (RouteRecipe,)
    result = DftSimulationPackage
