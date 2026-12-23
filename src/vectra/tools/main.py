"""Vectra command line for RTL development and package delivery."""

import json
import re
from functools import partial
from pathlib import Path
from typing import Annotated

import typer

from .._internal.errors import InvalidPackage
from .._internal.log_sections import file_links
from .._internal.packages.catalog import Catalog
from .._internal.packages.install import install
from .._internal.rtl.formats import as_yaml, file_list
from .._internal.rtl.inputs import BuildContext, source_list
from .._internal.rtl.model import SourceList
from .._internal.rtl.simulation import XceliumMode, run_simulation
from ..api import RtlRecipe
from ._completion import RtlTarget, RtlTop
from ._options import (
    DevOption,
    LogFileOption,
    LogLevelOption,
    RecipeOption,
    catalog_for_context,
    command_errors,
)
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
    conan_home: Path | None = None,
    remote: str | None = None,
    _log_level: LogLevelOption = None,
    _log_file: LogFileOption = None,
    links: Annotated[
        bool | None,
        typer.Option("--file-links/--no-file-links", help="Use file URLs in diagnostics."),
    ] = None,
) -> None:
    if links is not None:
        ctx.with_resource(file_links(enabled=links))
    ctx.obj = partial(Catalog, conan_home, remote=remote)


add_lock_command(app)
add_tree_command(app)
add_slang_command(app)
app.add_typer(create_workspace_app(), name="workspace")


@app.command("install")
def install_command(
    ctx: typer.Context,
    *,
    recipe: RecipeOption = Path("conanfile.py"),
    output_dir: Path | None = None,
    dev: DevOption = False,
) -> None:
    """Install dependencies and write direct inputs to inputs.yaml."""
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


rtl = typer.Typer(no_args_is_help=True, help="Create RTL projects and export source lists.")
add_init_rtl_project_command(rtl)
app.add_typer(rtl, name="rtl")


@rtl.command()
def sources(  # noqa: PLR0913
    ctx: typer.Context,
    top: RtlTop = None,
    *,
    recipe: RecipeOption = Path("conanfile.py"),
    target: RtlTarget = None,
    input_name: Annotated[str | None, typer.Option("--input")] = None,
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    fmt: Annotated[str, typer.Option("--format")] = "f",
    exclude_macros: bool = False,
    dev: DevOption = False,
) -> None:
    """Export a native file list or YAML for this recipe or a direct RTL input."""
    with command_errors():
        catalog = catalog_for_context(ctx)
        project = catalog.read_recipe(recipe)
        if input_name is None and not isinstance(project, RtlRecipe):
            raise InvalidPackage("Specify --input NAME to select a direct RTL input")
        if fmt not in ("yaml", "f"):
            raise InvalidPackage("Choose --format f or yaml")
        data = source_list(
            catalog,
            project,
            top,
            target=target,
            input_name=input_name,
            dev=dev,
            exclude_macros=exclude_macros,
        )
        text = as_yaml(data) if fmt == "yaml" else file_list(data)
        if output is None:
            typer.echo(text, nl=False)
        else:
            output.write_text(text, encoding="utf-8")


def _add_simulation(commands: typer.Typer, mode: XceliumMode | None = None) -> None:
    command = mode.value if mode else "run"
    help_text = {
        None: "Run an Icarus simulation.",
        XceliumMode.SIM: "Compile, elaborate and simulate with Xcelium.",
        XceliumMode.ELAB: "Compile and elaborate without running simulation.",
        XceliumMode.GUI: "Start an interactive Xcelium simulation.",
    }

    @commands.command(command, help=help_text[mode])
    def run(  # noqa: PLR0913 - CLI options.
        ctx: typer.Context,
        top: RtlTop = None,
        *,
        recipe: RecipeOption = Path("conanfile.py"),
        target: RtlTarget = "sim",
        generate_only: bool = False,
        dev: DevOption = True,
    ) -> None:
        """Simulate an explicit top or each top listed for the target."""
        with command_errors():
            catalog = catalog_for_context(ctx)
            project = catalog.read_recipe(recipe)
            if not isinstance(project, RtlRecipe):
                raise InvalidPackage("Simulation requires an RTL project")
            vendor = "cadence" if mode else "icarus"
            data = source_list(
                catalog,
                project,
                top,
                target=target,
                context=BuildContext(eda_vendor=vendor),
                dev=dev,
            )
            _run_tops(data, recipe.resolve().parent / ".vectra", mode, generate_only=generate_only)


def _run_tops(
    data: SourceList, root: Path, mode: XceliumMode | None, *, generate_only: bool
) -> None:
    if not data.tops:
        raise InvalidPackage("Pass TOP or list tops in sources.yaml")
    for name in dict.fromkeys(data.tops):
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", name):
            raise InvalidPackage(f"Expected a simple module name, got {name!r}")
        folder = root / "xcelium" / name / mode.value if mode else root / "icarus" / name
        folder.mkdir(parents=True, exist_ok=True)
        run_simulation(data, name, folder, mode=mode, generate_only=generate_only)
        typer.echo(folder)


icarus = typer.Typer(no_args_is_help=True)
_add_simulation(icarus)
app.add_typer(icarus, name="icarus")

xcelium = typer.Typer(no_args_is_help=True)
for mode in XceliumMode:
    _add_simulation(xcelium, mode)
app.add_typer(xcelium, name="xcelium")
