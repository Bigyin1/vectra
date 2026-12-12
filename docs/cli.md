# Vectra CLI reference

Install `vectra[cli]` in your flow's Python environment. The
`vectra.tools.cli` module provides Typer commands and reusable options for a
flow's own CLI. The examples below use the executable names from the
[stub flow](stub-flow.md#running-the-example).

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
  vectra-stub-rtl --log-level status compile-inputs -t synth
```

Vectra uses the same profile settings for `lock`, dependency resolution and
publication. The native Conan flags `--profile:host` and `--profile:build` are
available when invoking `conan` directly. For a fresh Conan home, use
`conan profile detect` with that home to create a default profile.

### Logging

`CONAN_LOG_LEVEL` can override Conan's verbosity independently of Vectra.

`quiet` keeps errors visible. `status` adds progress such as the profiles
used, the selected RTL target, and source counts. `debug` also shows the
effective target and File Sets for each resolved RTL component. Diagnostics
go to stderr, so stdout can be piped or redirected.

```sh
vectra-stub-rtl --log-level debug --log-file vectra.log compile-inputs -t synth
```

The CLI prefixes top-level records with `vectra:` and indents nested sections
by four spaces per level. Use indentation-based folding to collapse a component,
File Set, compiler attempt, or list of paths. Final errors and operation
summaries stay at the outer level.

With `--log-file`, Vectra formats RTL source locations in both the log and
stderr as local file links. In VS Code, Cmd+click on macOS or Ctrl+click on
Linux and Windows opens `file:///work/rtl/top.sv#L12,7` at line 12, column 7.
Open the log where the same absolute paths are accessible. Without
`--log-file`, the terminal keeps the usual `path:line:column` format.
YAML output and native tool diagnostics retain their original format.
Set `CONAN_LOG_LEVEL=warning` to reduce Conan progress output.

The log accumulates runs. Look for the latest `RTL resolution` timestamp
and follow the [single-unit debugging guide](single-unit.md#debug-a-run).

## Vectra configuration

The stub RTL CLI reads `.vectra.yaml` in the invocation directory when
present. Select a different file with `--config PATH` before the subcommand.
An explicit `--log-level` overrides the file.

```yaml
log_level: debug
experimental:
  single_unit: sort_packages
  on_check_error: error
```

| Mode | Effect |
|---|---|
| `off` | Preserve the expanded list without sorting or compiling it. |
| `check` | Compile the declared single unit with PySlang before the tool runs. Keep all inputs in order. |
| `sort_packages` (default) | Move package providers before their active users within each component, then check the list. Keep all inputs. |
| `narrow` | Validate the existing single-unit order and conservatively remove unused inputs. |
| `order` | Resolve single-unit file order and header roles, then apply the same conservative narrowing. |

The stub RTL CLI applies the selected mode to `compile-inputs`, `lint`,
`simulate`, and source resolution during RTL publication. In `sort_packages`,
Slang can select roots when the target has no tops. Other checking modes
require a selected top.

Set `experimental.on_check_error` to `warn` to log compiler diagnostics and
continue with the prepared list. The default `error` stops the command.
[Failures to establish an order](single-unit.md#handle-a-failed-check)
always stop the command.

## Recipe commands

| Command | Arguments and options | Result |
|---|---|---|
| `lock [RECIPE]` | Optional positional recipe path. `--update` checks the remote for newer revisions. | Creates or refreshes `conan.lock` next to the recipe. Without `--update`, Conan uses locally cached revisions when available. |
| `tree` | `--recipe FILE` | Shows the Conan dependencies resolved using the recipe's lockfile. `(*)` marks a subtree shown earlier. `(editable)` marks a workspace dependency. |
| `compile-inputs [TOP]` | `--recipe FILE`, `--target NAME` / `-t NAME`, `--output FILE` / `-o FILE`, `--check-single-unit`, `--exclude-macros` | Writes the resolved RTL compilation inputs as YAML, to stdout by default. |

All three commands use `./conanfile.py` when you omit the recipe path.
`lock` requires a Conan profile and rejects active editables. Create and
commit the lockfile before adding editable dependencies. `tree` and
`compile-inputs` use the existing lockfile and respect active editables.
`tree` lists each package's resolved Conan options next to its name, for
example `demo.cells/1.0 [tracks=9]`. It reads recipe metadata without
downloading package binaries or checking out Git sources.

`compile-inputs` uses the `default` target unless you pass `-t`. Supply a
top as the positional `TOP` argument or use the selected target's tops.
The report includes the flow's context, tops, defines, include directories,
Verilog libraries, and files in compilation order. The stub RTL app supplies
`eda_vendor` through its `--eda-vendor` group option. See [RTL source lists](sources-yaml.md)
for target and File Set syntax.

```sh
vectra-stub-rtl lock --update
vectra-stub-rtl tree --recipe ./conanfile.py
vectra-stub-rtl --eda-vendor cadence compile-inputs -t verif -o inputs.yml
```

### Check a single compilation unit

Pass `--check-single-unit` to validate the resolved list with PySlang and
report potentially unused files and libraries. This explicit check exits
with status 1 on compiler errors even when the flow uses
`on_check_error: warn`. For validation alone, set
`experimental.single_unit` to `check` in `.vectra.yaml`.
See [Single-unit RTL validation and narrowing](single-unit.md#validate-a-list)
for the command example, intentional exclusions, and diagnostics.

Use `--help` on any command for its usage. The stub team CLIs expose Typer's
`--install-completion` and `--show-completion` at the root. The RTL command
helpers use the local manifest for target and top suggestions.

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
    add_compile_inputs_command,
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


add_lock_command(app)
add_tree_command(app)
add_compile_inputs_command(app, context_factory=build_context)
app.add_typer(create_workspace_app(), name="workspace")
```

The recipe commands use the catalog factory in `ctx.obj` by default. You can
supply `catalog_factory=` to each registration helper to use your own setup.
The workspace group has its own catalog and options. When mounted as above,
place its global options after `workspace` and before `add`, `open`, or
another workspace subcommand.

The flow's Typer options define choices and defaults. Here Typer exposes
`--simulation-mode rtl|gate` as a group option. The context factory supplies
the same value to `compile-inputs` and to its top completion. In your own
commands, pass that context and `config=vectra_config(ctx)` to `source_list`.
Both `ConfigOption` and `vectra_config` are available in `vectra.tools.cli`. Use
`Annotated[str | None, rtl_top_argument(build_context)]` for context-aware
completion, or use `RtlTop` for the empty context.

Use `RecipeOption` and `RtlTarget` from `vectra.tools.cli` to share these
options in your commands. Create flow loggers with `vectra.get_logger(__name__)`
to use the same CLI log level. The flow defines tool calls such as `lint` and `simulate`.
