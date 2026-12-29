"""Vectra command line for RTL development and package delivery."""

import json
from functools import partial
from pathlib import Path
from typing import Annotated

import typer

from .._internal.errors import InvalidPackage
from .._internal.log_sections import file_links
from .._internal.packages.catalog import Catalog
from .._internal.packages.install import install
from .._internal.packages.records import Ref
from .._internal.rtl.formats import as_yaml, file_list
from .._internal.rtl.inputs import source_list
from ._completion import RtlTarget, RtlTop
from ._options import (
    DevOption,
    LogFileOption,
    LogLevelOption,
    RecipeOption,
    RtlFlags,
    catalog_for_context,
    command_errors,
    parse_flags,
)
from ._simulation import add_simulation_commands
from ._targets import targets
from .cli import (
    add_init_rtl_project_command,
    add_lock_command,
    add_slang_command,
    add_tree_command,
    create_workspace_app,
)

app = typer.Typer(no_args_is_help=True, help="Prepare hardware dependencies and run RTL tools.")


@app.callback()
def configure(
    ctx: typer.Context,
    *,
    conan_home: Path | None = None,
    remote: str | None = None,
    no_remote: Annotated[
        bool, typer.Option("--no-remote", help="Use only the Conan cache.")
    ] = False,
    _log_level: LogLevelOption = None,
    _log_file: LogFileOption = None,
    links: Annotated[
        bool | None,
        typer.Option("--file-links/--no-file-links", help="Use file URLs in diagnostics."),
    ] = None,
) -> None:
    if links is not None:
        ctx.with_resource(file_links(enabled=links))
    if no_remote and remote is not None:
        raise typer.BadParameter("Choose either --remote or --no-remote")
    ctx.obj = partial(Catalog, conan_home, remote="" if no_remote else remote)


add_lock_command(app)
add_tree_command(app)
add_slang_command(app)
app.add_typer(create_workspace_app(), name="workspace")


@app.command()
def requirements(
    ctx: typer.Context, ref: str, *, as_json: Annotated[bool, typer.Option("--json")] = False
) -> None:
    """List direct dependencies recorded in a published Vectra recipe."""
    with command_errors():
        recipe = catalog_for_context(ctx).published_recipe(Ref(ref))
        refs = sorted(map(str, recipe.requirements))
        if as_json:
            typer.echo(
                json.dumps(
                    {
                        "ref": recipe.reference,
                        "requires": refs,
                        "artifacts": recipe.record.artifacts.published(),
                        "pkg_types": recipe.record.pkg_types,
                    }
                )
            )
        else:
            for dependency in refs:
                typer.echo(dependency)


@app.command("install")
def install_command(
    ctx: typer.Context,
    *,
    recipe: RecipeOption = Path("conanfile.py"),
    output_dir: Path | None = None,
    dev: DevOption = False,
) -> None:
    """Install dependencies and group inputs by type in inputs.yaml."""
    with command_errors():
        catalog = catalog_for_context(ctx)
        path = install(catalog, catalog.read_recipe(recipe), output_dir=output_dir, dev=dev)
        typer.echo(path)


@app.command()
def publish(ctx: typer.Context, *, recipe: RecipeOption = Path("conanfile.py")) -> None:
    """Publish existing results without running tools."""
    with command_errors():
        catalog = catalog_for_context(ctx)
        result = catalog.publish(catalog.read_recipe(recipe))
        typer.echo(json.dumps(result.to_dict()))


add_simulation_commands(app)

rtl = typer.Typer(no_args_is_help=True, help="Create RTL projects and export source lists.")
add_init_rtl_project_command(rtl)
rtl.command()(targets)
app.add_typer(rtl, name="rtl")


@rtl.command()
def sources(  # noqa: PLR0913
    ctx: typer.Context,
    top: RtlTop = None,
    *,
    recipe: RecipeOption = Path("conanfile.py"),
    target: RtlTarget = None,
    flags: RtlFlags = None,
    input_name: Annotated[
        str | None,
        typer.Option("--input", help="Conan name of a dependency with sources.yaml."),
    ] = None,
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    fmt: Annotated[str, typer.Option("--format")] = "f",
    file_types: Annotated[
        list[str] | None, typer.Option("--file-type", help="Keep only this file type. Repeatable.")
    ] = None,
    exclude_macros: bool = False,
    dev: DevOption = False,
) -> None:
    """Export a native file list or YAML for this recipe or a dependency."""
    with command_errors():
        catalog = catalog_for_context(ctx)
        project = catalog.read_recipe(recipe)
        if fmt not in ("yaml", "f"):
            raise InvalidPackage("Choose --format f or yaml")
        data = source_list(
            catalog,
            project,
            top,
            target=target,
            input_name=input_name,
            flags=parse_flags(flags),
            dev=dev,
            exclude_macros=exclude_macros,
        )
        if file_types:
            data = data.select_types(*file_types)
        text = as_yaml(data) if fmt == "yaml" else file_list(data)
        if output is None:
            typer.echo(text, nl=False)
        else:
            output.write_text(text, encoding="utf-8")
