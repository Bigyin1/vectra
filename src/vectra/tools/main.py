"""Vectra command line for RTL development and package delivery."""

import json
import re
from collections.abc import Callable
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
from .._internal.rtl.model import BuildContext
from .._internal.rtl.tools.edam import SimulationMode
from .._internal.rtl.tools.simulation import Simulator, run_simulation
from ._completion import RtlTarget, RtlTop
from ._options import (
    DevOption,
    LogFileOption,
    LogLevelOption,
    RecipeOption,
    catalog_for_context,
    command_errors,
)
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
    input_name: Annotated[
        str | None,
        typer.Option("--input", help="Conan name of a direct or transitive RTL dependency."),
    ] = None,
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    fmt: Annotated[str, typer.Option("--format")] = "f",
    exclude_macros: bool = False,
    dev: DevOption = False,
) -> None:
    """Export a native file list or YAML for this recipe or an RTL input."""
    with command_errors():
        catalog = catalog_for_context(ctx)
        project = catalog.read_recipe(recipe)
        if input_name is None and "rtl" not in project.pkg_types:
            raise InvalidPackage("Specify --input NAME to select an RTL input")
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


def _add_simulation_mode(commands: typer.Typer, tool: Simulator, mode: SimulationMode) -> None:
    help_text = {
        SimulationMode.SIM: f"Compile, elaborate and simulate with {tool.label}.",
        SimulationMode.ELAB: "Compile and elaborate without running simulation.",
        SimulationMode.GUI: f"Start an interactive {tool.label} simulation.",
    }

    @commands.command(mode.value, help=help_text[mode])
    def run(  # noqa: PLR0913 - CLI options.
        ctx: typer.Context,
        top: RtlTop = None,
        *,
        recipe: RecipeOption = Path("conanfile.py"),
        target: RtlTarget = "sim",
        generate_only: bool = False,
        no_build: Annotated[
            bool, typer.Option("--no-build", help="Run an existing build without recompiling.")
        ] = False,
        dev: DevOption = True,
    ) -> None:
        """Simulate an explicit top or each top listed for the target."""
        with command_errors():
            catalog = catalog_for_context(ctx)
            if no_build and (generate_only or mode is SimulationMode.ELAB):
                raise typer.BadParameter("--no-build requires sim or gui without --generate-only")
            project = catalog.read_recipe(recipe)
            if "rtl" not in project.pkg_types:
                raise InvalidPackage("Simulation requires an RTL project")
            data = source_list(
                catalog,
                project,
                top,
                target=target,
                context=BuildContext(eda_vendor=tool.vendor),
                dev=dev,
            )
            execute = partial(
                run_simulation,
                data,
                tool=tool,
                mode=mode,
                generate_only=generate_only,
                no_build=no_build,
            )
            root = recipe.resolve().parent / ".vectra" / tool.key / data.target
            _run_tops(data.tops, root, execute)


def _run_tops(tops: tuple[str, ...], root: Path, execute: Callable[[str, Path], None]) -> None:
    if not tops:
        raise InvalidPackage("Pass TOP or list tops in sources.yaml")
    for name in dict.fromkeys(tops):
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", name):
            raise InvalidPackage(f"Expected a simple module name, got {name!r}")
        folder = root / name
        folder.mkdir(parents=True, exist_ok=True)
        execute(name, folder)
        typer.echo(folder)


for simulator in Simulator:
    commands = typer.Typer(
        no_args_is_help=True, help=f"Run RTL simulations with {simulator.label}."
    )
    for mode in simulator.modes:
        _add_simulation_mode(commands, simulator, mode)
    app.add_typer(commands, name=simulator.key)
