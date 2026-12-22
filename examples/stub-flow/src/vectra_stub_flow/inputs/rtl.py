"""Declare RTL inputs with the scope and pinning rules of Stub Flow."""

from vectra_rtl import RtlSources

from vectra.api.recipes import Input
from vectra.api.runtime import Package

from . import Groups, _FlowInput


def memory(ref: str) -> Input:
    return _FlowInput(ref, RtlSources, "runtime", group=Groups.MEMORIES, pin=True)


def private_memory(ref: str) -> Input:
    return _FlowInput(ref, RtlSources, "runtime", group=Groups.MEMORIES)


def technology(ref: str) -> Input:
    return _FlowInput(ref, RtlSources, "runtime", group=Groups.TECHNOLOGY, pin=True)


def private_technology(ref: str) -> Input:
    return _FlowInput(ref, RtlSources, "runtime", group=Groups.TECHNOLOGY)


def scripts(ref: str) -> Input:
    return _FlowInput(ref, Package, "dev", group=Groups.SCRIPTS)


def source(ref: str) -> Input:
    return _FlowInput(ref, RtlSources, "runtime", group=Groups.DESIGN)
