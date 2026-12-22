"""Synthesis with one RTL design and optional timing and layout inputs."""

from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from vectra_physical import Netlist, PhysicalFiles, PhysicalLayout, TimingModels
from vectra_rtl import RtlSources, SourceList, rtl

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Context, Dependencies, Interface, Result

from .reports import write_outputs

_EMPTY = PhysicalFiles((), ())
_T = TypeVar("_T", bound=Interface)


@dataclass(frozen=True, kw_only=True)
class SynthesisInputs:
    """Fully selected tool inputs, usable without a recipe or a Conan graph."""

    sources: SourceList
    liberty: PhysicalFiles = _EMPTY
    lef: PhysicalFiles = _EMPTY
    scripts: tuple[Path, ...] = ()


def synthesize(inputs: SynthesisInputs, directory: Path) -> Result:
    """Run the example synthesizer with the exact files selected by the caller."""
    return write_outputs(
        "synth",
        Netlist.create(netlist=directory / "synthesis" / "netlist.v"),
        rtl=inputs.sources.files,
        include_dirs=inputs.sources.incdirs,
        defines=inputs.sources.defines,
        vlibs=inputs.sources.vlibs,
        liberty=inputs.liberty,
        lef=inputs.lef,
        backend_scripts=inputs.scripts,
    )


def _declared(inputs: Dependencies, reader: type[_T]) -> tuple[_T, ...]:
    # A technology library may also publish RTL models. Only consider the
    # interfaces requested in the recipe and leave unrelated archives alone.
    return inputs.direct(
        interface=reader, select=lambda item: item.interface_type(reader.id) is not None
    )


def synthesis_inputs(ctx: Context) -> SynthesisInputs:
    """Use one unambiguous RTL root and treat direct physical inputs as libraries."""
    inputs = ctx.build_inputs
    designs = _declared(inputs, RtlSources)
    if len(designs) != 1:
        names = ", ".join(str(item.ref) for item in designs) or "none"
        raise InvalidPackage(f"{ctx.ref} requires one declared RTL design, got {names}")
    timing = _declared(inputs, TimingModels)
    layouts = _declared(inputs, PhysicalLayout)
    return SynthesisInputs(
        sources=rtl.sources(ctx, root=designs[0], target="synth"),
        liberty=PhysicalFiles((), tuple(item.liberty for item in timing)),
        lef=PhysicalFiles((), tuple(item.lef for item in layouts)),
    )


def _run(ctx: Context, directory: Path) -> Result:
    return synthesize(synthesis_inputs(ctx), directory)


class SynthesisRecipe(PackageRecipe):
    """Standalone synthesis using ordinary build inputs and the default context."""

    result = Netlist
    transform = staticmethod(_run)
