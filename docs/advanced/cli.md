# Building a flow CLI

[Flow development](README.md) · [Command reference](../cli.md) · [Python helpers](../api/tools.md#cli-registration)

Install `vectra-rtl[cli]` in the flow environment. Register only the commands
your flow uses. This example includes an initialization hook, a simulation
mode and commands for a multi-stage project.

## Register the commands in a flow

```python
from enum import Enum
from functools import partial
from pathlib import Path

import typer

from vectra.api.catalog import Catalog
from vectra_rtl import BuildContext
from vectra.tools.cli import (
    LogFileOption,
    LogLevelOption,
    add_stage_commands,
    add_lock_command,
    add_tree_command,
    create_workspace_app,
)
from vectra_rtl.cli import (
    ConfigOption,
    RtlInitContext,
    add_slang_command,
    add_init_rtl_project_command,
)

app = typer.Typer(no_args_is_help=True)


class SimulationMode(str, Enum):
    RTL = "rtl"
    GATE = "gate"


@app.callback()
def main(
    ctx: typer.Context,
    conan_home: Path | None = None,
    remote: str | None = None,
    simulation_mode: SimulationMode = SimulationMode.RTL,
    _config: ConfigOption = None,
    _log_level: LogLevelOption = None,
    _log_file: LogFileOption = None,
) -> None:
    ctx.obj = partial(Catalog, conan_home, remote=remote)


def build_context(ctx: typer.Context) -> BuildContext:
    assert ctx.parent is not None
    mode = SimulationMode(ctx.parent.params["simulation_mode"])
    return BuildContext(simulation_mode=mode.value)


def setup_flow(project: RtlInitContext) -> None:
    (project.project_dir / "scripts").mkdir(exist_ok=True)
    config = project.project_dir / "vectra.yaml"
    if config in project.created_files:
        with config.open("a", encoding="utf-8") as stream:
            stream.write("\nflow: demo\n")


add_init_rtl_project_command(app, post_init=setup_flow)
add_lock_command(app)
add_tree_command(app)
add_stage_commands(app)
add_slang_command(app, context_factory=build_context)
app.add_typer(create_workspace_app(), name="workspace")
```

## Customize project initialization

Pass `post_init` to extend `init` or omit it for the standard setup.
You can also rename the command with `name="init-rtl-project"`. The callback
runs once after Vectra prepares the templates and `.gitignore`, even when
rerunning the command creates no files. Make repeated calls safe.
`project_dir` and the paths in `created_files` are absolute. The latter
contains only files Vectra created on that run. `package` and `version` reflect
the CLI arguments and defaults. Vectra does not read an existing recipe.

Raise `ValueError` to report a setup problem. The command exits with an error
and leaves files already written in place so the user can fix the problem
and rerun `init`.

## Configure shared options

The recipe commands use the catalog factory in `ctx.obj` by default. You can
supply `catalog_factory=` to each registration helper to use your own setup.
The workspace group has its own catalog and options. When mounted as above,
place its global options after `workspace` and before `add`, `open`, or
another workspace subcommand.

The flow's Typer options define choices and defaults. Here Typer exposes
`--simulation-mode rtl|gate` as a group option. The context factory supplies
the same value to `slang` and its top completion. In your own
commands, pass that context and `config=vectra_config(ctx)` to `source_list`.
Both `ConfigOption` and `vectra_config` are available in `vectra_rtl.cli`. Use
`Annotated[str | None, rtl_top_argument(build_context)]` for context-aware
completion, or use `RtlTop` for the empty context.

Use `RecipeOption` from `vectra.tools.cli` and `RtlTarget` from `vectra_rtl.cli` to share these
options in your commands. Create flow loggers with `vectra.get_logger(__name__)`
to use the same CLI log level. The flow defines tool calls such as `lint` and `simulate`.

Register `add_stage_commands(app)` to use a component primary's stage plan.
For another component type, pass `recipe_factory=` with a function that
takes the Typer context, catalog and recipe path and returns a primary `StageRecipe`.

## Use the same context in a custom command

Use `rtl_command` to share catalog selection, configuration and error handling
with built-in commands. The example uses the `build_context` function above.

```python
from vectra.tools.cli import RecipeOption
from vectra_rtl.cli import RtlTarget, rtl_command


@app.command()
def files(
    ctx: typer.Context,
    path: RecipeOption = Path("conanfile.py"),
    target: RtlTarget = None,
) -> None:
    with rtl_command(ctx, path, build_context=build_context(ctx)) as rtl:
        for file in rtl.sources(target=target).files:
            typer.echo(file)
```

For a general recipe, `with recipe_command(ctx, path) as (catalog, recipe)`
loads the recipe without resolving its dependencies. Both context managers
use the catalog factory in `ctx.obj` and print command errors to stderr.

## Time a flow stage

Wrap the tool call in `vectra.timed` to use the same progress messages as Vectra.

```python
from vectra import timed

with timed("Running Xcelium"):
    run_xcelium()
```

At `status` and `debug` the CLI logs the start and elapsed time to stderr and
the optional `--log-file`. If the block raises, the timer logs `stopped` and
propagates the original exception. Pass `logger=get_logger(__name__)` to use a
named flow logger. Flow timers leave the RTL report's `timings_ms` unchanged.
