"""A small primary transformation that emits HDL before publication."""

from pathlib import Path

from vectra_rtl.context import RtlContext

from vectra.api.runtime import Stage, StageResult

from .stages import DesignRtlPackage


def generate_register(context: RtlContext, directory: Path) -> StageResult:
    """Generate a register from a width supplied by the design team."""
    width = int((context.recipe_dir / "width.txt").read_text())
    output = directory / "register.sv"
    output.write_text(
        f"module register(input logic clk, input logic [{width - 1}:0] d, "
        f"output logic [{width - 1}:0] q);\n"
        "  always_ff @(posedge clk) q <= d;\n"
        "endmodule\n"
    )
    return StageResult({"rtl/register.sv": output})


class GeneratedDesign(DesignRtlPackage):
    required_outputs = frozenset({"rtl/register.sv"})


GeneratedRTL = Stage(name="rtl", context=RtlContext, run=generate_register, result=GeneratedDesign)
