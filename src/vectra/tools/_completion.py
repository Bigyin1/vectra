"""Shell completions for local RTL source manifests."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Annotated

import typer

from .._internal.rtl.manifest import PACKAGED_SOURCES_MANIFEST, SOURCES_MANIFEST, SourcesManifest
from ..api.errors import InvalidPackage


def _manifest_for_completion(ctx: typer.Context) -> SourcesManifest | None:
    recipe_params = ("recipe", "path", "recipe_or_top")
    recipe = next((ctx.params[name] for name in recipe_params if ctx.params.get(name)), None)
    if recipe is None and ctx.args and any(name in ctx.params for name in recipe_params):
        # An incomplete option can leave the preceding positional recipe unparsed.
        recipe = ctx.args[0]
    try:
        root = Path(recipe or "conanfile.py").expanduser().resolve().parent
        packaged = root / PACKAGED_SOURCES_MANIFEST
        if not (root / SOURCES_MANIFEST).is_file() and packaged.is_file():
            return SourcesManifest.load(packaged.parent, manifest_path=packaged)
        return SourcesManifest.load(root)
    except (InvalidPackage, OSError, RuntimeError):
        # Completion is also requested while paths or manifests are being edited.
        return None


def _matching_names(names: Iterable[str], incomplete: str) -> list[str]:
    return sorted({name for name in names if name.startswith(incomplete)})


def _complete_target(ctx: typer.Context, incomplete: str) -> list[str]:
    manifest = _manifest_for_completion(ctx)
    return _matching_names(manifest.targets, incomplete) if manifest is not None else []


def _top_names(ctx: typer.Context, *, simulation: bool) -> list[str]:
    manifest = _manifest_for_completion(ctx)
    if manifest is None:
        return []
    target = ctx.params.get("target")
    if target is None and simulation:
        target = manifest.sim_target
    try:
        selected = manifest.select(target, SOURCES_MANIFEST)
    except InvalidPackage:
        return []
    if selected.tops:
        return selected.tops
    return [manifest.top] if not simulation and manifest.top is not None else []


def _complete_top(ctx: typer.Context, incomplete: str) -> list[str]:
    return _matching_names(_top_names(ctx, simulation=False), incomplete)


def _complete_testbench(ctx: typer.Context, incomplete: str) -> list[str]:
    return _matching_names(_top_names(ctx, simulation=True), incomplete)


RtlTarget = Annotated[
    str | None, typer.Option(help="RTL target from sources.yaml.", autocompletion=_complete_target)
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
