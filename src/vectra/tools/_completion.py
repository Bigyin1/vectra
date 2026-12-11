"""Shell completions for local RTL source manifests."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Annotated, cast

import typer

from .._internal.rtl.manifest import (
    PACKAGED_SOURCES_MANIFEST,
    SOURCES_MANIFEST,
    ContextSelector,
    FileSet,
    SourcePaths,
    SourcesManifest,
    resolve_fileset,
)
from .._internal.rtl.tops import discover_testbench_tops
from ..api.errors import InvalidPackage
from ..api.rtl import BuildContext
from ..api.rtl import RtlTarget as TargetName

_DEFAULT_EDA_VENDORS = ("cadence", "synopsys")


def _option_value(ctx: typer.Context, flag: str) -> object:
    for parameter in ctx.command.params:
        if flag in parameter.opts and parameter.name is not None:
            return ctx.params.get(parameter.name)
    return None


def _manifest_for_completion(ctx: typer.Context) -> tuple[Path, SourcesManifest] | None:
    recipe = cast("str | Path | None", _option_value(ctx, "--recipe"))
    try:
        root = Path(recipe or "conanfile.py").expanduser().resolve().parent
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


def _complete_top(ctx: typer.Context, incomplete: str) -> list[str]:
    loaded = _manifest_for_completion(ctx)
    if loaded is None:
        return []
    root, manifest = loaded
    try:
        target = cast("str | None", _option_value(ctx, "--target"))
        tops = _manifest_tops(ctx, root, manifest, target)
        return _matching_names(tops, incomplete)
    except (InvalidPackage, OSError, ValueError):
        return []


def _manifest_tops(
    ctx: typer.Context, root: Path, manifest: SourcesManifest, target: str | None
) -> list[str]:
    selection = manifest.select(target)
    tops = selection.definition.tops
    if tops is not None:
        return tops
    paths = SourcePaths(root, {})
    context = BuildContext(eda_vendor=cast("str | None", _option_value(ctx, "--eda-vendor")))
    files: list[Path] = []
    for name in selection.filesets:
        if manifest.discovers_tops(name):
            definition = manifest.filesets.get(name) or FileSet()
            cases = definition.selected({}, context, f"{root}, File Set {name!r}")
            files.extend(resolve_fileset(paths, definition, cases, name=name).files)
    return list(discover_testbench_tops(tuple(files)))


def _complete_eda_vendor(ctx: typer.Context, incomplete: str) -> list[str]:
    loaded = _manifest_for_completion(ctx)
    definitions = () if loaded is None else loaded[1].filesets.values()
    names = tuple(
        vendor
        for definition in definitions
        for selector in definition.select
        if isinstance(selector, ContextSelector) and selector.context == "eda_vendor"
        for vendor in selector.cases
    )
    return _matching_names(names or _DEFAULT_EDA_VENDORS, incomplete)


RtlTarget = Annotated[
    str | None,
    typer.Option("--target", "-t", help="Select an RTL target.", autocompletion=_complete_target),
]
RtlEdaVendor = Annotated[
    str | None,
    typer.Option(
        "--eda-vendor",
        help="EDA vendor name supplied to File Set selectors.",
        autocompletion=_complete_eda_vendor,
    ),
]
RtlTop = Annotated[
    str | None, typer.Argument(help="RTL or testbench top.", autocompletion=_complete_top)
]
