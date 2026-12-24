"""Shell completions for local RTL source manifests."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Annotated, cast

import typer

from .._internal import PACKAGED_SOURCES_MANIFEST, SOURCES_MANIFEST
from .._internal.errors import InvalidPackage
from .._internal.rtl.inputs import BuildContext
from .._internal.rtl.sources.manifest import SourcesManifest


def _option_value(ctx: typer.Context, flag: str) -> object:
    for parameter in ctx.command.params:
        if flag in parameter.opts and parameter.name is not None:
            return ctx.params.get(parameter.name)
    return None


def _manifest_for_completion(ctx: typer.Context) -> SourcesManifest | None:
    if _option_value(ctx, "--input"):
        # A dependency's targets cannot be inferred from the local recipe.
        return None
    recipe = cast("str | Path | None", _option_value(ctx, "--recipe"))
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
    return _matching_names(manifest.targets, incomplete) if manifest else []


def _empty_build_context(_ctx: typer.Context) -> BuildContext:
    return BuildContext()


def _complete_top(ctx: typer.Context, incomplete: str) -> list[str]:
    manifest = _manifest_for_completion(ctx)
    if manifest is None:
        return []
    try:
        target = cast("str | None", _option_value(ctx, "--target"))
        tops = manifest.select(target).definition.tops or ()
        return _matching_names(tops, incomplete)
    except (InvalidPackage, OSError, ValueError):
        return []


RtlTarget = Annotated[
    str | None,
    typer.Option(
        "--target", "-t", help="Select a declared RTL target.", autocompletion=_complete_target
    ),
]
RtlTop = Annotated[
    str | None, typer.Argument(help="RTL or testbench top.", autocompletion=_complete_top)
]
