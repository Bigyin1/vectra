"""Stub implementations of the DFT stages."""

from collections.abc import Mapping
from pathlib import Path

from vectra.api.records import JSON
from vectra.api.rtl import RtlPackage

from ..packages import (
    DftRtlPackage,
    DftSimulationPackage,
    LayoutPackage,
    NetlistPackage,
    ScanTclPackage,
)
from ..runtime import Stage, write_stub_outputs
from .context import DftContext


def insert_dft(context: DftContext, directory: Path, report: Mapping[str, JSON]) -> dict[str, Path]:
    """Write stub DFT-ready RTL from the source list prepared by the context."""
    sources = tuple(path.name for path in context.rtl_sources.files)
    return write_stub_outputs(
        directory,
        DftRtlPackage.output_names(context.rtl_ref.component),
        {**report, "tool_inputs": {"rtl_sources": sources}},
    )


def generate_scan_tcl(
    context: DftContext, directory: Path, report: Mapping[str, JSON]
) -> dict[str, Path]:
    """Consume the synthesized netlist and write stub scan Tcl."""
    netlist = context.upstream_package(NetlistPackage).netlist
    return write_stub_outputs(
        directory,
        ScanTclPackage.output_names(context.rtl_ref.component),
        {**report, "tool_inputs": {"netlist": netlist.name}},
    )


def simulate_vectors(
    context: DftContext, directory: Path, report: Mapping[str, JSON]
) -> dict[str, Path]:
    """Consume the routed netlist and write stub vector results."""
    netlist = context.upstream_package(LayoutPackage).routed_netlist
    return write_stub_outputs(
        directory,
        DftSimulationPackage.output_names(context.rtl_ref.component),
        {**report, "tool_inputs": {"netlist": netlist.name}},
    )


STAGES = (
    Stage(DftRtlPackage, (RtlPackage,), context_type=DftContext, run=insert_dft),
    Stage(ScanTclPackage, (NetlistPackage,), context_type=DftContext, run=generate_scan_tcl),
    Stage(DftSimulationPackage, (LayoutPackage,), context_type=DftContext, run=simulate_vectors),
)
