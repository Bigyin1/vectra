"""Shell completions for local RTL source manifests."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Annotated, cast

import typer
from typer.models import ArgumentInfo

from vectra.api.errors import InvalidPackage
from vectra_rtl import BuildContext
from vectra_rtl import RtlTarget as TargetName
from vectra_rtl._internal.sources.fileset import resolve_fileset
from vectra_rtl._internal.sources.manifest import SourcesManifest
from vectra_rtl._internal.sources.paths import (
    PACKAGED_SOURCES_MANIFEST,
    SOURCES_MANIFEST,
    SourcePaths,
)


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


def _manifest_tops(
    root: Path,
    manifest: SourcesManifest,
    target: str | None,
    context: BuildContext,
) -> tuple[str, ...]:
    paths = SourcePaths(root, {})

    def files_for(name: str) -> tuple[Path, ...]:
        definition = manifest.filesets[name]
        cases = definition.selected({}, context, f"{root}, File Set {name!r}")
        return resolve_fileset(paths, definition, cases, name=name).files

    return manifest.resolve_tops(manifest.select(target), files_for)


def _empty_build_context(_ctx: typer.Context) -> BuildContext:
    return BuildContext()


def rtl_top_argument(
    context_factory: Callable[[typer.Context], BuildContext],
    *,
    require_declared_target: bool = False,
) -> ArgumentInfo:
    """Create Typer metadata for a top argument that uses the flow's context.

    The factory runs during shell completion, where parsed group options are
    available even before their command callbacks run. Set require_declared_target
    for commands that do not accept fallback to the default target.
    """

    def complete_top(ctx: typer.Context, incomplete: str) -> list[str]:
        loaded = _manifest_for_completion(ctx)
        if loaded is None:
            return []
        root, manifest = loaded
        try:
            target = cast("str | None", _option_value(ctx, "--target"))
            if require_declared_target and (target or TargetName.DEFAULT) not in manifest.targets:
                return []
            tops = _manifest_tops(root, manifest, target, context_factory(ctx))
            return _matching_names(tops, incomplete)
        except (InvalidPackage, OSError, ValueError):
            return []

    return cast(
        ArgumentInfo, typer.Argument(help="RTL or testbench top.", autocompletion=complete_top)
    )


RtlTarget = Annotated[
    str | None,
    typer.Option("--target", "-t", help="Select an RTL target.", autocompletion=_complete_target),
]
RtlTop = Annotated[str | None, rtl_top_argument(_empty_build_context)]
