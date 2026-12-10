"""Shell completions for local RTL source manifests."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Annotated

import typer

from .._internal.rtl.manifest import (
    PACKAGED_SOURCES_MANIFEST,
    SOURCES_MANIFEST,
    FileSet,
    SourcePaths,
    SourcesManifest,
    resolve_fileset,
)
from .._internal.rtl.tops import discover_testbench_tops
from ..api.errors import InvalidPackage
from ..api.rtl import BuildContext
from ..api.rtl import RtlTarget as TargetName


def _manifest_for_completion(ctx: typer.Context) -> tuple[Path, SourcesManifest] | None:
    recipe = ctx.params.get("recipe") or ctx.params.get("path") or "conanfile.py"
    try:
        root = Path(recipe).expanduser().resolve().parent
        packaged = root / PACKAGED_SOURCES_MANIFEST
        if not (root / SOURCES_MANIFEST).is_file() and packaged.is_file():
            return packaged.parent, SourcesManifest.load(packaged.parent, manifest_path=packaged)
        return root, SourcesManifest.load(root)
    except (InvalidPackage, OSError, RuntimeError):
        # Completion is also requested while paths or manifests are being edited.
        return None


def _matching_names(names: Iterable[str], incomplete: str) -> list[str]:
    return sorted({name for name in names if name.startswith(incomplete)})


def _complete_target(ctx: typer.Context, incomplete: str) -> list[str]:
    loaded = _manifest_for_completion(ctx)
    names = map(str, TargetName) if loaded is None else loaded[1].target_names
    return _matching_names(names, incomplete)


def _top_names(ctx: typer.Context, *, simulation: bool) -> list[str]:
    loaded = _manifest_for_completion(ctx)
    if loaded is None:
        return []
    root, manifest = loaded
    try:
        target = ctx.params.get("target", TargetName.SIM if simulation else None)
        return _manifest_tops(ctx, root, manifest, target)
    except (InvalidPackage, OSError, ValueError):
        return []


def _manifest_tops(
    ctx: typer.Context, root: Path, manifest: SourcesManifest, target: str | None
) -> list[str]:
    selection = manifest.select(target)
    tops = selection.definition.tops
    if tops is not None:
        return tops
    if "testbench" not in selection.filesets:
        return []
    definition = manifest.filesets.get("testbench", FileSet())
    context = BuildContext(eda_vendor=ctx.params.get("eda_vendor"))
    selectors = definition.selected({}, context, f"{root}, File Set 'testbench'")
    inputs = resolve_fileset(SourcePaths(root, {}), "testbench", definition, selectors)
    return list(discover_testbench_tops(inputs.files))


def _complete_top(ctx: typer.Context, incomplete: str) -> list[str]:
    return _matching_names(_top_names(ctx, simulation=False), incomplete)


def _complete_testbench(ctx: typer.Context, incomplete: str) -> list[str]:
    return _matching_names(_top_names(ctx, simulation=True), incomplete)


RtlTarget = Annotated[
    str | None, typer.Option(help="Select an RTL target.", autocompletion=_complete_target)
]
RtlEdaVendor = Annotated[
    str | None, typer.Option("--eda-vendor", help="EDA vendor name supplied to File Set selectors.")
]
RtlTop = Annotated[
    str | None, typer.Option("--top", help="RTL top module.", autocompletion=_complete_top)
]
RtlTestbench = Annotated[
    str | None, typer.Option("--top", help="Testbench top.", autocompletion=_complete_testbench)
]
RtlTopArgument = Annotated[
    str | None, typer.Argument(help="RTL top module.", autocompletion=_complete_top)
]
RtlTestbenchArgument = Annotated[
    str | None, typer.Argument(help="Testbench top.", autocompletion=_complete_testbench)
]
