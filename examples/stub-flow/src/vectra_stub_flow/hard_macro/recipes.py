"""Compose team-owned stages and bind them to Conan recipes."""

from vectra_rtl.recipes import RtlRecipe

from vectra.api.recipes import StageRecipe

from ..be.stages import PnR, PnRWithScan, Synthesis
from ..dft.stages import DftInsertion, DftSimulation, ScanTcl
from ..rtl.stages import RTL


class PrimaryRecipe(RtlRecipe):
    component_kind = "hard-macro"
    primary_stage = RTL
    stages = (DftInsertion, Synthesis, ScanTcl, PnR, PnRWithScan, DftSimulation)


class ToolRecipe(StageRecipe):
    component_recipe = PrimaryRecipe
    track_sources = True


class DftInsertionRecipe(ToolRecipe):
    definition = DftInsertion


class SynthesisRecipe(ToolRecipe):
    definition = Synthesis


class ScanTclRecipe(ToolRecipe):
    definition = ScanTcl


class PnRRecipe(ToolRecipe):
    definition = PnR


class PnRWithScanRecipe(ToolRecipe):
    definition = PnRWithScan


class DftSimulationRecipe(ToolRecipe):
    definition = DftSimulation
