"""Describe selected dependencies to the project CLI."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from vectra_physical import PhysicalFiles, PhysicalInputs

from vectra.api.records import JSON, Ref
from vectra.api.runtime import Dependencies

if TYPE_CHECKING:
    from .stage import StubContext


def input_summary(ref: Ref, file_names: Iterable[str]) -> dict[str, JSON]:
    """Report a package reference and its file names without opening the files."""
    return {"ref": str(ref), "files": tuple(sorted(file_names))}


def macro_summary(inputs: PhysicalInputs, *views: PhysicalFiles) -> dict[str, JSON]:
    """List only the macro files consumed by this tool."""
    macros: dict[str, JSON] = {}
    for index, macro in enumerate(inputs.macros):
        macros[macro.ref.package_name] = input_summary(
            macro.ref, (view.macros[index].name for view in views)
        )
    return {"macros": macros}


def _summary(inputs: Dependencies) -> dict[str, JSON]:
    return {
        package.ref.package_name: input_summary(package.ref, package.file_names)
        for package in inputs.direct(metadata_only=True)
    }


def describe_inputs(ctx: StubContext) -> dict[str, JSON]:
    """Collect inspection output for the team CLI without running a transformation."""
    return {
        "stage": ctx.command,
        "build_inputs": _summary(ctx.build_inputs),
        "dependencies": _summary(ctx.dependencies),
        **ctx.input_metadata(),
    }
