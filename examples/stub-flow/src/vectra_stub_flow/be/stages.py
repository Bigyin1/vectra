"""Stub implementations of synthesis and physical implementation."""

from collections.abc import Mapping
from pathlib import Path

from vectra.api.records import JSON

from ..packages import DftRtlPackage, LayoutPackage, NetlistPackage, ScanTclPackage
from ..runtime import Stage, write_stub_outputs
from .context import BackendContext


def synthesize(
    context: BackendContext, directory: Path, report: Mapping[str, JSON]
) -> dict[str, Path]:
    """Consume DFT-ready RTL and write a stub netlist."""
    rtl = context.upstream_package(DftRtlPackage).rtl
    return write_stub_outputs(
        directory,
        NetlistPackage.output_names(context.rtl_ref.component),
        {**report, "tool_inputs": {"rtl": rtl.name}},
    )


def route(context: BackendContext, directory: Path, report: Mapping[str, JSON]) -> dict[str, Path]:
    """Consume the synthesized netlist and scan Tcl and write layout outputs."""
    netlist = context.upstream_package(NetlistPackage).netlist
    scan_tcl = context.upstream_package(ScanTclPackage).scan_tcl
    return write_stub_outputs(
        directory,
        LayoutPackage.output_names(context.rtl_ref.component),
        {**report, "tool_inputs": {"netlist": netlist.name, "scan_tcl": scan_tcl.name}},
    )


STAGES = (
    Stage(NetlistPackage, (DftRtlPackage,), context_type=BackendContext, run=synthesize),
    Stage(LayoutPackage, (NetlistPackage, ScanTclPackage), context_type=BackendContext, run=route),
)
