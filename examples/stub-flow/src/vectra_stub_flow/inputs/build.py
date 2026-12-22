"""Declare build inputs with the scope and groups of Stub Flow."""

from vectra_physical import PhysicalData, PnRResult

from vectra.api.recipes import Input
from vectra.api.records import Ref
from vectra.api.runtime import Package

from ..naming import component_name, stage_ref
from . import Groups, PnR, _FlowInput


def memory(ref: str) -> Input:
    return _FlowInput(ref, PhysicalData, "build", group=Groups.MEMORIES)


def technology(ref: str) -> Input:
    return _FlowInput(ref, PhysicalData, "build", group=Groups.TECHNOLOGY)


def scripts(ref: str) -> Input:
    return _FlowInput(ref, Package, "build", group=Groups.SCRIPTS)


def macro_pnr(ref: str | Ref) -> Input:
    """Expand component/version. A Ref always names the exact layout package."""
    if isinstance(ref, str):
        component, _, version = ref.partition("/")
        if component_name(component) is None:
            ref = stage_ref(component, PnR.stage, version)
    return _FlowInput(str(ref), PnRResult, "build", group=Groups.MACROS)
