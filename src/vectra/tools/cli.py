"""Reusable Typer commands; requires the vectra[cli] optional dependency."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, cast

import typer

from .._internal.rtl.inputs import resolve_sources
from .._internal.rtl.report import (
    report_yaml,
    source_changes,
    source_list_yaml,
    source_origins,
    source_targets,
)
from ..api.catalog import Catalog
from ..api.errors import CatalogError, InvalidPackage
from ..api.recipes import RtlRecipe
from ..api.records import JSON, Ref
from ..api.workspace import Workspace

if TYPE_CHECKING:
    from .._internal.dependency_graph import Graph
    from .._internal.rtl.inputs import SourceContribution
    from ..api.rtl import SourceList

ProjectDir = Annotated[Path, typer.Option(help="Project containing conanws.yml.")]
SourceDirectory = Annotated[
    Path | None,
    typer.Option(help="Git checkout root. The package supplies the recipe subdirectory."),
]

_RecipePath = Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)]
_RtlTarget = Annotated[str | None, typer.Option(help="RTL target from sources.yaml.")]
_SourceOutput = Annotated[
    Path | None,
    typer.Option("--output", "-o", dir_okay=False, writable=True, help="Write YAML to this file."),
]
_MacroViews = Callable[[Catalog, tuple[Ref, ...]], Mapping[Ref, Mapping[str, Path]]]


@dataclass(frozen=True)
class _SourceOptions:
    module: str | None
    target: str | None
    physical: bool
    origins: bool
    diff: str | None


@contextmanager
def _command_errors() -> Iterator[None]:
    try:
        yield
    except (CatalogError, OSError, ValueError, TypeError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error


def _catalog(ctx: typer.Context) -> Catalog:
    factory = Catalog if ctx.obj is None else cast(Callable[[], Catalog], ctx.obj)
    return factory()


def _workspace(ctx: typer.Context, project_dir: Path) -> Workspace:
    return Workspace(_catalog(ctx), project_dir / "conanws.yml")


def _init(ctx: typer.Context, project_dir: ProjectDir = Path(".")) -> None:
    """Initialize a native workspace."""
    with _command_errors():
        _workspace(ctx, project_dir).init()


def _add(ctx: typer.Context, directory: Path, project_dir: ProjectDir = Path(".")) -> None:
    """Register an existing package directory with Conan."""
    with _command_errors():
        source = directory.expanduser().resolve()
        _workspace(ctx, project_dir).add(source)
        typer.echo(source)


def _open(
    ctx: typer.Context,
    ref: str,
    project_dir: ProjectDir = Path("."),
    directory: SourceDirectory = None,
) -> None:
    """Obtain a package repository and register it in the workspace."""
    with _command_errors():
        typer.echo(_workspace(ctx, project_dir).open(Ref(ref), directory=directory))


def _remove(ctx: typer.Context, directory: Path, project_dir: ProjectDir = Path(".")) -> None:
    """Unregister a directory while preserving its contents."""
    with _command_errors():
        _workspace(ctx, project_dir).remove(directory)
        typer.echo(f"Removed {directory}")


def _list(ctx: typer.Context, project_dir: ProjectDir = Path(".")) -> None:
    """List package references and paths of registered editable packages."""
    with _command_errors():
        for ref, path in sorted(_workspace(ctx, project_dir).members.items()):
            typer.echo(f"{ref}\t{path}")


def _resolve_source_view(
    graph: Graph, recipe: RtlRecipe, options: _SourceOptions, target: str | None
) -> tuple[SourceList, dict[str, JSON] | None]:
    contributions: dict[Ref, SourceContribution] | None = {} if options.origins else None
    sources = resolve_sources(
        graph,
        options.module,
        target,
        exclude_macros=options.physical,
        recipe=recipe,
        origins=contributions,
    )
    return sources, source_origins(contributions) if contributions is not None else None


def _physical_details(
    catalog: Catalog, macros: tuple[Ref, ...], macro_views: _MacroViews | None
) -> dict[str, JSON]:
    result: dict[str, JSON] = {"macros": tuple(map(str, macros))}
    if macro_views is not None:
        result["macro_views"] = {
            str(ref): {role: str(path) for role, path in paths.items()}
            for ref, paths in macro_views(catalog, macros).items()
        }
    return result


def _source_report(
    catalog: Catalog, recipe: RtlRecipe, options: _SourceOptions, macro_views: _MacroViews | None
) -> str:
    graph = recipe._resolve(catalog)
    sources, origins = _resolve_source_view(graph, recipe, options, options.target)
    details = _physical_details(catalog, sources.macros, macro_views) if options.physical else {}
    if options.diff is None:
        if origins is not None:
            details["origins"] = origins
        return source_list_yaml(sources, details=details)

    baseline, baseline_origins = _resolve_source_view(graph, recipe, options, options.diff)
    if origins is not None:
        details["origins"] = {"before": baseline_origins, "after": origins}
    return report_yaml(
        {
            "from_target": options.diff,
            "to_target": options.target or recipe._release_target(recipe._release_sources()),
            "changes": source_changes(baseline, sources),
            **details,
        }
    )


def add_sources_command(
    app: typer.Typer,
    *,
    catalog_factory: Callable[[typer.Context], Catalog] = _catalog,
    macro_views: _MacroViews | None = None,
) -> None:
    """Register ``sources`` on a flow's CLI.

    The default uses the catalog factory in ``ctx.obj`` or the standard Conan
    configuration. Supply a factory to use a different context convention.
    A flow can supply ``macro_views`` to resolve the physical files for the
    selected macro references. Return the file paths by artifact role and
    key each set by the reference of the physical package that supplies it.
    """

    @app.command()
    def sources(  # noqa: PLR0913 - Typer exposes each CLI option in the signature.
        ctx: typer.Context,
        path: _RecipePath = Path("conanfile.py"),
        *,
        module: str | None = None,
        target: _RtlTarget = None,
        output: _SourceOutput = None,
        physical: Annotated[
            bool, typer.Option("--physical", help="Use the RTL inputs for physical lint.")
        ] = False,
        origins: Annotated[
            bool, typer.Option("--origins", help="Show inputs by contributing component.")
        ] = False,
        diff: Annotated[str | None, typer.Option(help="Compare against this RTL target.")] = None,
        list_targets: Annotated[
            bool, typer.Option("--list-targets", help="List available targets from sources.yaml.")
        ] = False,
    ) -> None:
        """Show the resolved RTL source list as YAML."""
        if list_targets and any(
            (module is not None, target is not None, diff is not None, physical, origins)
        ):
            raise typer.BadParameter(
                "Specify just the recipe and optional --output.", param_hint="--list-targets"
            )
        with _command_errors():
            catalog = catalog_factory(ctx)
            recipe = catalog.read_recipe(path)
            if not isinstance(recipe, RtlRecipe):
                raise InvalidPackage(f"{path} must inherit from RtlRecipe")
            if list_targets:
                manifest = recipe._release_sources()
                report = report_yaml(source_targets(manifest, recipe._release_target(manifest)))
            else:
                options = _SourceOptions(module, target, physical, origins, diff)
                report = _source_report(catalog, recipe, options, macro_views)
            if output is None:
                typer.echo(report, nl=False)
            else:
                output.write_text(report, encoding="utf-8")


def create_workspace_app(*, catalog_factory: Callable[[], Catalog] = Catalog) -> typer.Typer:
    """Build a workspace group for app.add_typer(..., name="workspace").

    The factory is called only when a command runs, never for help. It can return
    the flow's configured Catalog. Explicit Conan options select the catalog
    for that invocation.
    """
    app = typer.Typer(
        no_args_is_help=True, add_completion=False, help="Manage editable dependencies."
    )

    @app.callback()
    def configure(
        ctx: typer.Context, conan_home: Path | None = None, remote: str | None = None
    ) -> None:
        ctx.obj = (
            catalog_factory
            if conan_home is None and remote is None
            else partial(Catalog, conan_home, remote=remote)
        )

    app.command("add")(_add)
    app.command("init")(_init)
    app.command("open")(_open)
    app.command("remove")(_remove)
    app.command("list")(_list)
    return app


__all__ = ["add_sources_command", "create_workspace_app"]
