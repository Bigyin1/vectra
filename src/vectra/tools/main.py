"""Vectra command line for RTL development and package delivery."""

import json
import re
from functools import partial
from pathlib import Path
from typing import Annotated

import typer

from .._internal.rtl.formats import as_yaml, file_list
from .._internal.rtl.metadata import has_rtl_inputs
from .._internal.rtl.simulation import run_icarus, run_xcelium
from ..api.catalog import Catalog
from ..api.errors import InvalidPackage
from ..api.install import install
from ..api.recipes import RtlRecipe
from ..api.rtl import BuildContext, source_list
from ._completion import RtlTarget, RtlTop
from ._options import (
    ConfigOption,
    LogFileOption,
    LogLevelOption,
    RecipeOption,
    catalog_for_context,
    command_errors,
    vectra_config,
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
    _config: ConfigOption = None,
) -> None:
    ctx.obj = partial(Catalog, conan_home, remote=remote)


add_init_rtl_project_command(app)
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
) -> None:
    """Download dependencies. Write inputs.yaml for non-RTL projects."""
    with command_errors():
        catalog = catalog_for_context(ctx)
        path = install(catalog, catalog.read_recipe(recipe), output_dir=output_dir)
        if path:
            typer.echo(path)


@app.command()
def publish(ctx: typer.Context, *, recipe: RecipeOption = Path("conanfile.py")) -> None:
    """Publish existing results without running tools."""
    with command_errors():
        catalog = catalog_for_context(ctx)
        result = catalog.read_recipe(recipe).publish(catalog)
        typer.echo(json.dumps(result.to_dict()))


@app.command()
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
) -> None:
    """Export a native file list or YAML for this recipe or a direct RTL input."""
    with command_errors():
        catalog = catalog_for_context(ctx)
        project = catalog.read_recipe(recipe)
        if input_name is not None:
            graph = project._resolve(catalog)
            matches = [
                dep
                for dep in graph.dependencies()
                if dep.ref.package_name == input_name and has_rtl_inputs(dep)
            ]
            if len(matches) != 1:
                raise InvalidPackage(f"Expected a direct RTL input named {input_name}")
            root = matches[0].ref
        elif not isinstance(project, RtlRecipe):
            raise InvalidPackage("Specify --input NAME to select a direct RTL input")
        if fmt not in ("yaml", "f"):
            raise InvalidPackage("Choose --format f or yaml")
        data = source_list(
            catalog,
            root if input_name else project,
            top,
            target=target,
            lockfile=project.lockfile,
            exclude_macros=exclude_macros,
            config=vectra_config(ctx),
        )
        text = as_yaml(data) if fmt == "yaml" else file_list(data)
        if output is None:
            typer.echo(text, nl=False)
        else:
            output.write_text(text, encoding="utf-8")


def _simulator(tool: str) -> typer.Typer:
    commands = typer.Typer(no_args_is_help=True)

    @commands.command()
    def run(
        ctx: typer.Context,
        top: RtlTop = None,
        *,
        recipe: RecipeOption = Path("conanfile.py"),
        target: RtlTarget = "sim",
        generate_only: bool = False,
    ) -> None:
        """Simulate an explicit top or each top listed for the target."""
        with command_errors():
            catalog = catalog_for_context(ctx)
            project = catalog.read_recipe(recipe)
            if not isinstance(project, RtlRecipe):
                raise InvalidPackage("Simulation requires an RTL project")
            vendor = "cadence" if tool == "xcelium" else "icarus"
            data = source_list(
                catalog,
                project,
                top,
                target=target,
                context=BuildContext(eda_vendor=vendor),
                config=vectra_config(ctx),
            )
            if not data.tops:
                raise InvalidPackage("Pass TOP or list tops in sources.yaml")
            for name in dict.fromkeys(data.tops):
                if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", name):
                    raise InvalidPackage(f"Expected a simple module name, got {name!r}")
                folder = recipe.resolve().parent / ".vectra" / tool / name
                folder.mkdir(parents=True, exist_ok=True)
                runner = run_icarus if tool == "icarus" else run_xcelium
                runner(data, name, folder, generate_only=generate_only)
                typer.echo(folder)

    return commands


for simulator in ("icarus", "xcelium"):
    app.add_typer(_simulator(simulator), name=simulator)
