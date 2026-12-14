# Vectra CLI reference

Install `vectra[cli]` in your flow's Python environment. The
`vectra.tools.cli` module provides Typer commands and reusable options for a
flow's own CLI. The examples below use the executable names from the
[stub flow](stub-flow.md#running-the-example).

## Initialize an RTL project

```sh
vectra-stub-rtl init demo.counter --project-dir counter
cd counter
# Add counter.sv and review the recipe and targets.
vectra-stub-rtl lock
vectra-stub-rtl compile-inputs counter
```

`init [PACKAGE]` defaults to the current directory, `local.<directory>`
in lowercase and version `0.1.0`. Pass a `namespace.component` name or set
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
  vectra-stub-rtl --log-level status compile-inputs -t synth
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
ordering shows how many package files moved. Narrowing compares the original
and final counts of files, include directories and Verilog libraries.
`debug` adds each component's effective target and File Sets. Progress and
diagnostics go to stderr, so stdout can be piped or redirected.

Vectra masks URL user information in Conan errors and warnings at every level.
Review other output, including tool commands, before sharing a log.

```sh
vectra-stub-rtl --log-level debug --log-file vectra.log compile-inputs -t synth
```

The CLI prefixes top-level records with `vectra:` and indents nested sections
by four spaces per level. Use indentation-based folding to collapse a component,
File Set, compilation, or list of paths. Final errors and operation
summaries stay at the outer level.

During source generation, [package order warnings](single-unit.md#sort-packages-only)
go to stderr at `warning` (default), `status` and `debug`. Use `quiet` to
suppress them. Run `check-single-unit` for grouped diagnostics.

By default, when logging to a file, Vectra formats RTL source locations in the log and
stderr as local file links. In VS Code, Cmd+click on macOS or Ctrl+click on
Linux and Windows opens `file:///work/rtl/top.sv#L12,7` at line 12, column 7.
Open the log where the same absolute paths are accessible. With no log file,
the terminal keeps the usual `path:line:column` format.
YAML output and native tool diagnostics retain their original format.
Set `CONAN_LOG_LEVEL=warning` to reduce Conan progress output.

The log accumulates runs. Find the latest `RTL resolution` timestamp and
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

This example turns on detailed logs and reports for package sorting and narrowing.

```yaml
log_level: debug
log_file: vectra.log
diagnostics:
  pyslang_warnings: false
  max_items: 50
  max_errors: 100
  file_links: true
auto_incdirs: true
tool_cwd: .
timescale: 1ns/1ps
single_unit: true
ordering: packages
narrow: true
reports:
  directory: .vectra/reports
  compile_inputs: true
  dependency_tree: true
  single_unit: true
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
rejects unknown fields inside `diagnostics` and `reports`.
A misspelled top-level key is treated as a flow setting.

PySlang warnings are off by default, including at the `debug` log level.
Set `diagnostics.pyslang_warnings: true` to collect them in checks and reports.
Compiler errors, duplicate definitions and Vectra's own package ordering
warnings remain enabled.

`diagnostics.max_items` limits debug previews to 12 items by default.
For `check-single-unit`, `max_errors` limits distinct error groups across
components and causes, starting with input and ordering errors. Repeated
occurrences count once toward this limit. Group counts and the summary
cover all occurrences. Debug mode shows up to `max_items` examples per group.
Raw compiler previews and API exception messages count individual errors.
By default intermediate previews use `max_items` and the final error list
is unlimited. Both limits must be positive integers. The API retains the full `validate_single_unit` report.
Set `file_links` to `true` or `false` to override automatic link formatting.

The top-level [`timescale`](single-unit.md#time-scale) sets PySlang's fallback
for elements without a time scale. Use `null` to disable the fallback.
See [include search](single-unit.md#include-search) for `auto_incdirs` and
`tool_cwd`, and [RTL compilation modes](single-unit.md) for `single_unit`,
`ordering` and `narrow`.

### Resolution reports

All three reports are opt-in. The RTL API writes the selected files after
resolving inputs, using the existing Conan graph and PySlang results.

| Switch under `reports` | File | Contents |
|---|---|---|
| `compile_inputs` | `compile-inputs.yaml` | Prepared tool inputs with the same fields as `compile-inputs`, plus report metadata. |
| `dependency_tree` | `dependency-tree.yaml` | Root reference, package options and direct dependencies. Shared nodes appear once. |
| `single_unit` | `single-unit.yaml` | File Sets, package moves, header lookups, diagnostics, narrowing statistics and timings. |

When [an explicit root target](sources-yaml.md#root-overrides)
replaces a request, `compile-inputs` and all three reports include
`target_overrides`. Each entry identifies the `component`, the consumer
(`requested_by`), its `requested` target, the `root_target` and the
locally `selected` target after fallback.

`reports.single_unit` controls the diagnostic report in either compilation mode.
The report records `single_unit`, `ordering` and `narrow` under `options`.

Vectra creates `reports.directory` (default `.vectra/reports`) on demand.
Each call replaces the selected reports. A single call resolving multiple
testbenches writes one set per `tb-<top>` subdirectory. Choose separate
directories for concurrent runs.

Each saved YAML report includes a `run_id` and two ISO 8601 timestamps in UTC.
All reports from one RTL resolution share the same `run_id` and `started_at`,
including reports for different testbenches. Each file has its own `generated_at`
recorded just before writing. Compare IDs before combining results.

If a testbench fails during preparation, each remaining selected testbench
receives a `skipped` report with `reason: previous_failure` and `failed_top`.
A failure before testbench selection can only update root reports.
If a report cannot be written, Vectra logs the destination and cause, tries
the other requested reports and preserves the original RTL diagnostics.
A successful compilation with a failed write still exits with code 1.

At `status` or `debug`, the log records the path, run ID and time spent
serializing and writing each report. The regular `compile-inputs` output
(stdout or `--output`) stays independent of the run.

Source generation records `prepared` in `single-unit.yaml`, even when
PySlang produced no diagnostics. Only a successful `check-single-unit`
records `passed`. A failed check records `failed` and preserves the list for
inspection.

- `rollup` counts all errors and warnings by origin, component and cause before
  display limits. A cause groups matching severity, code and message across
  locations. Design warnings group by code alone. This is a frequency summary,
  so one underlying problem can still contribute multiple diagnostics.
- Read `order_errors`, `design_errors` and `order_warnings` as lists of
  records. The report includes `design_warnings` and `design_warnings_omitted`
  only when `options.pyslang_warnings` is true. Each record has `code`, `message`, `file`, `line`, `column`,
  `component`, `origin` and an optional `hint`. Locations are one-based when
  known. Headers belong to the component compiling the including input.
  `local` denotes the root, `inherited` a dependency, and `unknown` an
  unattributed issue. Unavailable fields are null.
- If one file reaches the [parse error limit](single-unit.md#validate-a-list),
  `unused_analysis.reason` is `parse_error_limit`. Each affected file has one
  summary with its first location. The optional `occurrences` field counts
  errors represented by that entry and contributes to the rollup.
- `includes`, `package_moves`, `order_warnings` and `design_warnings` each show
  the first `diagnostics.max_items` entries (12 by default). Each section has
  an `_omitted` counter, for example `includes_omitted`. Use `log_level: debug`
  to write all entries. Errors, totals and include usage always use the full data.
- `encrypted_files` and `encrypted_vlibs` identify [encrypted models](sources-yaml.md#encrypted-models)
  omitted from PySlang and retained in the tool inputs. `blackbox_files` and
  `blackbox_vlibs` identify [leaf models](sources-yaml.md#leaf-models).
  `suppressed_modules` lists the actual missing names that matched a
  `modules` entry, including matches from glob patterns.
- `unused_analysis.status` is `completed` or `skipped`. A skipped analysis
  records a reason and omits the candidate lists. A completed analysis
  reports `unused_files`, `unused_vlibs` and `unused_incdirs`, possibly empty.
- `narrowing.status` is `skipped` when narrowing did not run, `unchanged`
  when no candidates were found, `accepted` if any reduction succeeded, or
  `rolled_back` if every trial failed. For an accepted result, `partial: true`
  means some candidates were retained, even if the last trial failed.
- `narrowing.trimmed_models: true` records removal of unused leaf models.
  This can succeed without any recompilation attempts.
- `narrowing.attempts` records each actual trial in order. Modes are `full`,
  `files`, `independent_files`, `vlibs` and `incdirs`. Candidate counts include
  earlier accepted removals. Each entry gives the elapsed time, acceptance
  and any rejection reason. `check-single-unit` always skips narrowing.
- `reduction_error_diffs` lists trials that changed raw PySlang errors, even
  if a subsequent trial succeeded. Each entry has a one-based `attempt`
  number and `added` and `removed` totals with up to `diagnostics.max_items`
  examples per side. `reduction_fallback` explains a final rollback.

`removed_files`, `removed_vlibs` and `removed_incdirs` show what narrowing
actually removed.

Use these fields to investigate a run.

- `source_groups` has one entry per File Set that contributes compilation
  inputs. It records the component, target, File Set name, the complete
  `add` list including selected cases, and the files before sorting. The
  first matching File Set owns each file.
- `package_moves` shows actual package file moves. Positions `from` and `to`
  start at 1 in the full source list, before narrowing. A change of rank
  among packages indicates dependency ordering. Other moves put packages
  ahead of ordinary files.
- `timescale` shows the PySlang fallback used for this run.
- `tool_cwd` and `auto_incdirs` record the working directory and root discovery
  setting. `auto_incdirs_overrides` maps dependency references to settings
  that differ from the root.
- `includes` traces directives in the prepared order, including nested
  includes. Check the source line, expanded name, status (`loaded`, `skipped`
  or `missing`) and resolved path. `incdir_usage` distinguishes direct lookups,
  local or guarded includes, omission checks, uncertain origins and unused
  directories. `not_analyzed` means no assessment was made.
- `statistics` compares input and output counts. `package_files` counts files
  containing packages. `package_detection` identifies active PySlang declarations
  or literal declarations when preparation skipped compilation.
- `timings_ms` lists phases that ran. `package_order` includes `dependency_graph`
  and `narrowing` includes `trial_compile`. Use `elapsed_ms` for total preparation
  time, excluding Conan resolution and report writing.

If preparation fails before a list is available, `compile-inputs.yaml`
contains a failed status and diagnostics. A recipe, graph or manifest
resolution failure replaces the enabled reports in the report directory
with a failure summary. Reports may contain absolute paths and defines. Review them before sharing.

## Recipe commands

| Command | Arguments and options | Result |
|---|---|---|
| `lock [RECIPE]` | Optional positional recipe path. `--update` checks the remote for newer revisions. | Creates or refreshes `conan.lock` next to the recipe. Without `--update`, Conan uses locally cached revisions when available. |
| `tree` | `--recipe FILE` | Shows the Conan dependencies resolved using the recipe's lockfile. `(*)` marks a subtree shown earlier. `(editable)` marks a workspace dependency. |
| `compile-inputs [TOP]` | `--recipe FILE`, `--target NAME` / `-t NAME`, `--output FILE` / `-o FILE`, `--exclude-macros` | Writes the resolved RTL compilation inputs as YAML, to stdout by default. |
| `check-single-unit [TOP]` | `--recipe FILE`, `--target NAME` / `-t NAME`, `--exclude-macros` | Checks RTL with PySlang and reports unused inputs. |

All four commands use `./conanfile.py` when you omit the recipe path.
`lock` requires a Conan profile and rejects active editables. Create and
commit the lockfile before adding editable dependencies. `tree`,
`compile-inputs` and `check-single-unit` use the existing lockfile and respect active editables.
`tree` lists each package's resolved Conan options next to its name, for
example `demo.cells/1.0 [tracks=9]`. It reads recipe metadata without
downloading package binaries or checking out Git sources.

`compile-inputs` and `check-single-unit` use the `default` target unless you pass `-t`. Supply a
top as the positional `TOP` argument to override the selected target's tops.
Both commands check that each selected top is active in the root component
after preprocessing and package ordering. This also applies to manual order.
An invalid selection shows preprocessing failures and ordering warnings
before stopping. Use `testbench_patterns` in `sources.yaml` to customize
[testbench discovery](sources-yaml.md) and shell completion.

`compile-inputs` can list a library with no tops. `check-single-unit` requires
at least one top from the command line, the target's `tops` or testbench
discovery. This prevents PySlang from treating every uninstantiated wrapper
as a root and checking it with default parameters.

The `compile-inputs` report includes the compilation mode, context, tops,
defines, time scale, include directories, Verilog libraries and files in compilation order.
`tool_cwd` is the absolute directory searched before `incdirs`, or `null`
for local include lookup. Keep this setting when reusing a narrowed list. The stub RTL app supplies
`eda_vendor` through its `--eda-vendor` group option. See [RTL source lists](sources-yaml.md)
for target and File Set syntax.

```sh
vectra-stub-rtl lock --update
vectra-stub-rtl tree --recipe ./conanfile.py
vectra-stub-rtl --eda-vendor cadence compile-inputs -t verif -o inputs.yml
```

### Check RTL inputs

```sh
vectra-stub-rtl check-single-unit soc --recipe conanfile.py -t synth
```

The command checks the resolved list before narrowing. It uses one shared
compilation unit by default and a separate unit per file with `single_unit: false`.
Unused candidates go to stdout on success. Diagnostics go to stderr in separate groups.

- **File order and inputs** covers late package declarations, missing inputs
  and preprocessor issues. For an unknown macro, the check points to its
  first later active definition in the same compilation unit. If a header
  defines it, the hint identifies the file that includes the header. Check
  the suggested File Set order and `incdirs`.
  If a move changes effective settings such as `timescale`, the command warns
  and keeps the sorted list.
- **Design** covers issues such as assignment width and type mismatches.

The check groups details by component and cause, shows one example per group
and ends stderr with counts by origin and component plus repeated errors.
When `diagnostics.pyslang_warnings` is enabled, the check shows a count
of design warnings. Select `--log-level debug` to see their details. Console warning previews respect
`diagnostics.max_items`. Warnings alone return status 0. Errors return status 1.
`validate_single_unit(inputs)` and the CLI both check package declaration order
and group diagnostics by category. Register `add_check_single_unit_command` in
any Typer flow. See [validation rules](single-unit.md#validate-a-list) for
intentional omissions and package ordering.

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
    add_check_single_unit_command,
    add_compile_inputs_command,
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


add_init_rtl_project_command(app)  # Or pass name="init-rtl-project".
add_lock_command(app)
add_tree_command(app)
add_compile_inputs_command(app, context_factory=build_context)
add_check_single_unit_command(app, context_factory=build_context)
app.add_typer(create_workspace_app(), name="workspace")
```

The recipe commands use the catalog factory in `ctx.obj` by default. You can
supply `catalog_factory=` to each registration helper to use your own setup.
The workspace group has its own catalog and options. When mounted as above,
place its global options after `workspace` and before `add`, `open`, or
another workspace subcommand.

The flow's Typer options define choices and defaults. Here Typer exposes
`--simulation-mode rtl|gate` as a group option. The context factory supplies
the same value to both RTL commands and their top completions. In your own
commands, pass that context and `config=vectra_config(ctx)` to `source_list`.
Both `ConfigOption` and `vectra_config` are available in `vectra.tools.cli`. Use
`Annotated[str | None, rtl_top_argument(build_context)]` for context-aware
completion, or use `RtlTop` for the empty context.

Use `RecipeOption` and `RtlTarget` from `vectra.tools.cli` to share these
options in your commands. Create flow loggers with `vectra.get_logger(__name__)`
to use the same CLI log level. The flow defines tool calls such as `lint` and `simulate`.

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
