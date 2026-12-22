"""A small RTL transformation that emits HDL before publication."""

from pathlib import Path

from vectra_rtl import RtlSources
from vectra_rtl.context import RtlContext

from vectra.api.recipes import Transformation
from vectra.api.runtime import Artifact, Result

from ..hard_macro.recipes import RtlRecipe


def generate_register(context: RtlContext, directory: Path) -> Result:
    """Generate a register from a width supplied by the design team."""
    width = int((context.recipe_dir / "width.txt").read_text())
    output = directory / "register.sv"
    output.write_text(
        f"module register(input logic clk, input logic [{width - 1}:0] d, "
        f"output logic [{width - 1}:0] q);\n"
        "  always_ff @(posedge clk) q <= d;\n"
        "endmodule\n"
    )
    return GeneratedDesign.create(register=output)


class GeneratedDesign(RtlSources):
    id = RtlSources.id
    version = "1.0"
    register = Artifact("rtl/register.sv")


class GeneratedRtlRecipe(RtlRecipe):
    track_sources = False
    result = GeneratedDesign
    transform = Transformation(RtlContext, generate_register)
