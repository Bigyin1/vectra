"""Shell completions for local RTL source manifests."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Annotated, cast

import typer
from typer.models import ArgumentInfo

from .._internal.rtl.manifest import (
    PACKAGED_SOURCES_MANIFEST,
    SOURCES_MANIFEST,
    SourcePaths,
    SourcesManifest,
    resolve_fileset,
)
from .._internal.rtl.tops import discover_testbench_tops
from ..api.config import VectraConfig
from ..api.errors import InvalidPackage
from ..api.rtl import BuildContext
from ..api.rtl import RtlTarget as TargetName

_COMPLETION_CONFIG = "vectra.completion_config"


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
    *,
    config_path: Path | None,
) -> list[str]:
    selection = manifest.select(target)
    tops = selection.definition.tops
    if tops is not None:
        return tops
    paths = SourcePaths(root, {})
    files: list[Path] = []
    for name in selection.filesets:
        if manifest.discovers_tops(name):
            definition = manifest.filesets[name]
            cases = definition.selected({}, context, f"{root}, File Set {name!r}")
            files.extend(resolve_fileset(paths, definition, cases, name=name).files)
    config = VectraConfig.load(config_path) if config_path else VectraConfig()
    return list(discover_testbench_tops(tuple(files), config.testbench_patterns))


def _empty_build_context(_ctx: typer.Context) -> BuildContext:
    return BuildContext()


def rtl_top_argument(context_factory: Callable[[typer.Context], BuildContext]) -> ArgumentInfo:
    """Create Typer metadata for a top argument that uses the flow's context.

    The factory runs during shell completion, where parsed group options are
    available even before their command callbacks run.
    """

    def complete_top(ctx: typer.Context, incomplete: str) -> list[str]:
        loaded = _manifest_for_completion(ctx)
        if loaded is None:
            return []
        root, manifest = loaded
        try:
            target = cast("str | None", _option_value(ctx, "--target"))
            tops = _manifest_tops(
                root,
                manifest,
                target,
                context_factory(ctx),
                config_path=ctx.meta.get(_COMPLETION_CONFIG),
            )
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
