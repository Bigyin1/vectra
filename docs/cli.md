# Vectra CLI reference

Install `vectra[cli]` in your flow's Python environment. The
`vectra.tools.cli` module provides Typer commands and reusable options for a
flow's own CLI. The examples below use the executable names from the
[stub flow](stub-flow.md#running-the-example).

## Initialize an RTL project

```sh
vectra-stub-rtl init demo-counter --project-dir counter
cd counter
# Add counter.sv and review the recipe and targets.
vectra-stub-rtl lock
vectra-stub-rtl slang counter
```

`init [PACKAGE]` defaults to the current directory, `local-<directory>`
in lowercase and version `0.1.0`. Pass a Conan package name or set
`--version` to choose different coordinates. The command creates a soft IP
recipe in `conanfile.py`, a [source manifest](sources-yaml.md) in `sources.yaml`
and project defaults in `vectra.yaml`. The starter includes all Verilog and
SystemVerilog sources under the project root. The comments show how to separate
a testbench and define explicit targets.

Run `init` again to fill in missing files. It keeps existing project files and
appends missing ignore rules for local Conan workspaces, environments, build
outputs, reports and logs. It requires no Conan profile. Run `lock` separately
after configuring Conan and declaring dependencies. Commit `conan.lock` with
the project.

## Conan and logging options

The stub team CLIs and workspace CLI accept these options before the subcommand.

| Option | Meaning |
|---|---|
| `--conan-home PATH` | Select a Conan home. With the flag omitted, Conan checks `.conanrc`, then `CONAN_HOME`, then `~/.conan2`. |
| `--remote NAME` | Select a configured Conan remote. Specify one when multiple remotes are enabled. |
| `--log-level LEVEL` | Set Vectra and Conan verbosity. Choose `quiet`, `warning` (default), `status`, or `debug`. |
| `--log-file PATH` | Append diagnostics from command execution to a file while keeping them on stderr. |

### Selecting Conan profiles

The Vectra commands use Conan's default profiles for the selected Conan home.
Conan tries the environment variable first, then the setting in that home's
`global.conf`, then the profile named `default`.

| Conan context | Override for one invocation | Persistent setting in `global.conf` |
|---|---|---|
| Host | `CONAN_DEFAULT_PROFILE` | `core:default_profile` |
| Build | `CONAN_DEFAULT_BUILD_PROFILE` | `core:default_build_profile` |

For each context, use a profile name from the selected home's `profiles/`
directory or an absolute path to a profile file.

```sh
CONAN_DEFAULT_PROFILE=rtl-host CONAN_DEFAULT_BUILD_PROFILE=build \
  vectra-stub-rtl --log-level status slang -t synth
```

Vectra uses the same profile settings for `lock`, dependency resolution and
publication. The native Conan flags `--profile:host` and `--profile:build` are
available when invoking `conan` directly. For a fresh Conan home, use
`conan profile detect` with that home to create a default profile.

### Logging

`CONAN_LOG_LEVEL` can override Conan's verbosity independently of Vectra.

`quiet` keeps errors visible. `status` shows the selected profiles, target,
tops and progress through the RTL flow. It times Conan graph resolution,
source collection, PySlang phases and the complete RTL preparation. The graph
counts workspace and packaged dependencies, excluding the root. Package
ordering shows how many package files moved.
`debug` adds each component's effective target and File Sets. Progress and
diagnostics go to stderr, so stdout can be piped or redirected.

Vectra masks URL user information in Conan errors and warnings at every level.
Review other output, including tool commands, before sharing a log.

```sh
vectra-stub-rtl --log-level debug --log-file vectra.log slang -t synth
```

The CLI prefixes top-level records with `vectra:` and indents nested sections
by four spaces per level. Use indentation-based folding to collapse a component,
File Set, compilation, or list of paths. Final errors and operation
summaries stay at the outer level.

During source generation, [package order warnings](single-unit.md#sort-packages-only)
go to stderr at `warning` (default), `status` and `debug`. Use `quiet` to
suppress them. Run `slang` for grouped diagnostics.

By default, when logging to a file, Vectra formats RTL source locations in the log and
stderr as local file links. In VS Code, Cmd+click on macOS or Ctrl+click on
Linux and Windows opens `file:///work/rtl/top.sv#L12,7` at line 12, column 7.
Open the log where the same absolute paths are accessible. With no log file,
the terminal keeps the usual `path:line:column` format.
YAML output and native tool diagnostics retain their original format.
Set `CONAN_LOG_LEVEL=warning` to reduce Conan progress output.

Terminal colors stay in the console. Vectra strips ANSI color codes from log
files and Slang input errors in YAML.

The log accumulates runs. Find the latest `RTL resolution` or `run_slang` timestamp and
look under `sort_packages` for the reason behind each move.

## Vectra configuration

The stub RTL CLI reads `vectra.yaml` in the invocation directory when
present. Select a different file with `--config PATH` before the subcommand.
Explicit `--log-level` and `--log-file` options take precedence regardless
of argument order. Relative paths start at the working directory.

Commit `vectra.yaml` alongside `conanfile.py` to share the project's defaults.
`--config` selects the root configuration for this run. Its
[ordering policy](single-unit.md#sort-packages-only) applies to every dependency.
Each component declares its own File Sets in `sources.yaml`. Dependencies
can override [header discovery](single-unit.md#include-search) for their own
files using `auto_incdirs` in `vectra.yaml` alongside `conanfile.py`.

This example enables automatic include discovery and configures Slang.

```yaml
log_level: warning
diagnostics:
  max_items: 12
  max_errors: 100
  file_links: true
auto_incdirs: true
tool_cwd: .
single_unit: true
sort_packages: true
slang:
  timescale: 1ns/1ps
  warnings: false
  local_only: false
  compat_vcs: false
  args: []
  report: .vectra/reports/slang.yaml
```

The same configuration works with any flow that passes `vectra_config(ctx)`
to the RTL API. The flow chooses its command names, target and build context,
including the EDA vendor. The CLI mirrors stderr to `log_file`. When using
the Python API directly, the file receives Vectra log records during RTL
resolution. Both append to the file. The parent directory must exist.

Flows can add their own top-level fields to `vectra.yaml`. For example,
a flow can group its settings under a key of its choice.

```yaml
my_flow:
  simulator: xcelium
```

Read these fields through `config.model_extra` after `VectraConfig.load(path)`
or `vectra_config(ctx)`. The flow validates its own settings. Vectra still
rejects unknown fields inside `diagnostics` and `slang`.
A misspelled top-level key is treated as a flow setting.

PySlang warnings are off by default, including at the `debug` log level.
Set `slang.warnings: true` to collect them in checks and reports.
Compiler errors, duplicate definitions and Vectra's own package ordering
warnings remain enabled.

`diagnostics.max_items` limits debug previews to 12 items by default.
For `slang`, `max_errors` limits distinct error groups across
components and causes, starting with input and ordering errors. Repeated
occurrences count once toward this limit. Group counts and the summary
cover all occurrences. Debug mode shows up to `max_items` examples per group.
Raw compiler previews and API exception messages count individual errors.
By default intermediate previews use `max_items` and the final error list
is unlimited. Both limits must be positive integers. The API retains the full `run_slang` report.
Set `file_links` to `true` or `false` to override automatic link formatting.

The root `single_unit` and `sort_packages` options apply to the whole graph.
See [RTL compilation](single-unit.md) for header discovery, `tool_cwd` and
the default [time scale](single-unit.md#time-scale).

Set `slang.compat_vcs: true` to pass `--compat=vcs` to PySlang during
package sorting, top validation and the `slang` check. The default is `false`.
This changes some language rules and gives explicit include paths priority
when local lookup is enabled (`tool_cwd: null`). Vectra still checks the order
of package declarations. The flow chooses the actual simulator.
The CLI and API use the severity assigned by the configured Slang driver.
Disabling warnings leaves diagnostics promoted to errors visible.

Use `slang.args` for extra PySlang compiler options. Each list item is one
argument. Use `--std=1800-2017` or `-GWIDTH=32` for values.
Set compatibility only through `slang.compat_vcs`. The CLI rejects `--compat` in `args`.
Vectra also accepts flags starting with `--allow-`, `--relax-`, `--max-`,
`--ignore-` and `--disallow-`. PySlang checks the option names and values.
For example, `--ignore-unknown-modules` suppresses all missing modules,
including typos. Leave `args` empty by default. Keep source paths, defines
and tops in `sources.yaml` so all tools use the same inputs.

## Recipe commands

| Command | Arguments and options | Result |
|---|---|---|
| `lock [RECIPE]` | Optional positional recipe path. `--update` checks the remote for newer revisions. | Creates or refreshes `conan.lock` next to the recipe. Without `--update`, Conan uses locally cached revisions when available. |
| `tree` | `--recipe FILE` | Shows the Conan dependencies resolved using the recipe's lockfile. `(*)` marks a subtree shown earlier. `(editable)` marks a workspace dependency. |
| `slang [TOP]` | `--recipe FILE`, `--target NAME` / `-t NAME`, `--output FILE` / `-o FILE`, `--exclude-macros`, `--local-only` / `--all-packages` | Checks RTL and writes a YAML report. |

All three commands default to `./conanfile.py`. Create and commit `conan.lock`
before adding editable dependencies. `lock` requires a profile and rejects
active editables. `tree` and `slang` use the existing lockfile and respect
active editables. `tree` shows resolved options such as `demo.cells/1.0 [tracks=9]`
without downloading binaries or checking out Git sources.

### Stage selection

Register `add_stage_commands(app)` to use the RTL primary's stage plan.
For a different component type or a custom selection policy, pass
`plan_factory=` with a function that takes the Typer context, catalog and
recipe path and returns a `StagePlan`.

| Command | Behavior |
| --- | --- |
| `stages COMPONENT [--verbose]` | Show published histories, mark selected results and optionally include binary references and rejection reasons. |
| `stage-lock` | Create a snapshot of the primary's dependencies or validate the existing one. |
| `stage-lock --update` | Fill compatible `null` entries while preserving all existing pins. |
| `stage-lock --refresh` | Recompute all selections under the current primary constraints. |
| `stage-lock --refresh --component demo-cpu` | Select the newest compatible final result and its history for one component. |

Use `stage-lock --update` to complete a branch and `stage-lock --refresh --component demo-cpu`
to move to a newer completed implementation. If the newer result requires
different intermediate versions, only a refresh can change them.

Run these commands against the primary using `--recipe FILE`. Only that recipe
owns `vectra.lock`, located beside its `conanfile.py`. The optional `--config`
has no effect on the lock path. Component refresh keeps the exact primary
revision, Conan package ID and all other component selections. It requires a
completed final result. Failed updates leave the file untouched.

A missing stage stays unavailable until an explicit update. The regular
`lock` command manages `conan.lock` independently for each recipe.
[Selection rules](flow-design.md#selecting-stage-results)

### Check RTL inputs

```sh
vectra-stub-rtl slang soc --recipe conanfile.py -t synth
vectra-stub-rtl slang --local-only -t sim
vectra-stub-rtl --eda-vendor cadence slang -t verif -o build/verif.yaml
```

`slang` selects the `default` target unless you pass `-t`. The optional
positional `TOP` overrides the target's tops. The check needs at least one
top from the CLI, the target or [testbench discovery](sources-yaml.md).
It sorts packages according to `sort_packages` and checks the final compilation
in the configured mode. See [validation rules](single-unit.md#validate-a-list).

Set `slang.local_only: true` in `vectra.yaml` or pass `--local-only` to hide
dependency errors and warnings in the console and YAML, even at debug level.
The recipe selected by `--recipe` is local. Editable dependencies count as
dependencies. Headers belong to the primary file that includes them.
Global diagnostics without an owner stay visible. Use `--all-packages` to
override the setting for one run. Compiler warnings still require `slang.warnings: true`.

The full design is checked. Dependency errors still fail the command.
The summary and `rollup.by_origin.inherited` count hidden diagnostics.
Component and cause breakdowns cover only visible diagnostics.

Progress, diagnostics and the summary go to stderr. A successful compilation
prints a confirmation on stdout. The exit code is 1 on input, compilation or
report write failures. A warning alone does not fail the check.

### Slang report

Only the `slang` command writes a report. The default destination is
`.vectra/reports/slang.yaml`. Set `slang.report` in `vectra.yaml` or pass
`--output` to override it for one call. Paths are relative to the invocation
directory. A failed resolution also writes a failed result when possible.

- `status` is `passed` or `failed`. The report starts with a run ID, UTC
  timestamps, elapsed time and a `rollup` by component, origin and cause.
- `order_errors` and `order_warnings` cover file order and inputs.
  `design_errors` and optional `design_warnings` cover the design.
  Each entry carries a code, message, location, component and origin where known.
- `input_files`, `source_groups`, `output_files` and `package_moves` explain
  the final order. Positions start at 1. `incdirs` and `vlibs` retain tool order.
- `includes` tracks header lookups. `suppressed_modules` records known
  black boxes and modules supplied by intentionally omitted File Sets.
  `target_overrides` records dependency target conflicts resolved by the root.
- `diagnostics.max_items` bounds the two warning lists, package moves and
  includes. Each list has a matching `_omitted` count. Debug mode includes
  all visible entries. Display limits never truncate visible error groups.

Use `--help` for command usage. The stub CLIs offer Typer's
`--install-completion` and `--show-completion` at the root.

## Workspace commands

Workspace commands take `--project-dir DIR` after the subcommand. It defaults
to the current directory and identifies the project with `conanws.yml`.

| Command | What it does |
|---|---|
| `init` | Creates the native Conan workspace. |
| `add RECIPE_DIR` | Registers a local directory containing `conanfile.py` as editable. Initializes the workspace if needed. |
| `open REF [--directory CHECKOUT]` | Opens the published Git checkout and registers the package's recipe subdirectory as editable. With no checkout path, the repository is placed beside the workspace project. |
| `list` | Prints registered package references and their recipe directories. |
| `remove RECIPE_DIR` | Removes the editable registration and preserves the checkout. |

```sh
vectra-stub-workspace add ../stdlib/rtl --project-dir .
vectra-stub-workspace list
```

## Register the commands in a flow

```python
from enum import Enum
from functools import partial
from pathlib import Path

import typer

from vectra.api.catalog import Catalog
from vectra.api.rtl import BuildContext
from vectra.tools.cli import (
    ConfigOption,
    LogFileOption,
    LogLevelOption,
    RtlInitContext,
    add_slang_command,
    add_stage_commands,
    add_init_rtl_project_command,
    add_lock_command,
    add_tree_command,
    create_workspace_app,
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

The recipe commands use the catalog factory in `ctx.obj` by default. You can
supply `catalog_factory=` to each registration helper to use your own setup.
The workspace group has its own catalog and options. When mounted as above,
place its global options after `workspace` and before `add`, `open`, or
another workspace subcommand.

The flow's Typer options define choices and defaults. Here Typer exposes
`--simulation-mode rtl|gate` as a group option. The context factory supplies
the same value to `slang` and its top completion. In your own
commands, pass that context and `config=vectra_config(ctx)` to `source_list`.
Both `ConfigOption` and `vectra_config` are available in `vectra.tools.cli`. Use
`Annotated[str | None, rtl_top_argument(build_context)]` for context-aware
completion, or use `RtlTop` for the empty context.

Use `RecipeOption` and `RtlTarget` from `vectra.tools.cli` to share these
options in your commands. Create flow loggers with `vectra.get_logger(__name__)`
to use the same CLI log level. The flow defines tool calls such as `lint` and `simulate`.

### Use the same context in a custom command

Use `rtl_command` to share catalog selection, configuration and error handling
with built-in commands. The example uses the `build_context` function above.

```python
from vectra.tools.cli import RecipeOption, RtlTarget, rtl_command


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

### Time a flow stage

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
