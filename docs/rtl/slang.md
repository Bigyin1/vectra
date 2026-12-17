# Checking RTL with Slang

[RTL quickstart](README.md) · [Configuration](../configuration.md) · [Compilation](compilation.md)

Use `slang` to elaborate the selected tops and write a diagnostic report.
The regular source list API only prepares inputs and checks selected top
declarations.

## Run the check

`slang [TOP]` accepts `--recipe FILE`, `--target NAME` (`-t`), `--output FILE`
(`-o`), `--exclude-macros` and `--local-only` or `--all-packages`.

```sh
vectra-stub-rtl slang soc --recipe conanfile.py -t synth
vectra-stub-rtl slang --local-only -t sim
vectra-stub-rtl --eda-vendor cadence slang -t verif -o build/verif.yaml
```

`slang` selects the `default` target unless you pass `-t`. The optional
positional `TOP` overrides the target's tops. The check needs at least one
top from the CLI, the target or [testbench discovery](sources-yaml.md#testbench-discovery).
It sorts packages according to `sort_packages` and checks the final compilation
in the configured mode. See [validation rules](#validation-rules).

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

## Slang report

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

## Compiler options

The flow passes [`vectra.yaml`](../configuration.md) settings to PySlang.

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

## Validation rules

Both `slang` and `run_slang(inputs)`
require at least one selected top. Pass a name such as `slang soc`
if the target provides none. Libraries without tops still support source
generation and package sorting. Source generation only requires an active
declaration for each requested top. Strict checks also elaborate the
selected roots with parameter defaults. If a tool must supply a parameter
value, pass the corresponding `-G` override in `slang.args`.

If PySlang finds 50 or more syntax errors in one file, Vectra stops before
elaboration and reports the first location and error count for each affected
file. This limit applies after parsing. Preprocessor and design diagnostics
do not count toward it. The check fails. Ordinary tool runs warn and keep
the original list without sorting or top validation.

Base64-like text near the first error suggests an encrypted model. Verify the
file format and move encrypted inputs to a [separate File Set](variants.md#encrypted-models)
with `encrypted: true`. Remove any direct Verilog includes of those files.
Vectra never excludes a file based on this heuristic.

The check also covers manual order. For example, `defs.sv`
must precede a file that imports `defs::*` or uses `defs::word_t`, even when
PySlang accepts the reverse order. The command shows both locations and
groups file-order and input problems separately from design diagnostics.

Vectra passes `-Wnone` to PySlang by default. Slang can still create raw
diagnostics internally. Vectra skips formatting compiler warnings and
keeps its own package ordering advice. Set `slang.warnings: true`
in `vectra.yaml` to enable `-Wextra`, including width truncation warnings.
For a manually constructed
`SourceList`, pass `slang=SlangOptions(warnings=True)` from `vectra.api.config`.

A missing module is allowed if it is a known black box or belongs to an
unselected File Set. Explicitly excluding a required module with `exclude`
still causes an error.

## Python API

```python
from vectra.api.slang import run_slang

report = run_slang(inputs)
for issue in report.visible_issues:
    print(issue.component, issue.code, issue.origin)
```

In Python, `report = run_slang(inputs)` checks the supplied order.
For raw input lists, `run_slang(inputs, sort_packages=True)` sorts packages
and checks the result in one call.
Missing or invalid roots raise `InvalidPackage` before design diagnostics.
Use `report.issues` for typed diagnostics and `report.rollup` for counts.
For example, `issue.code`, `issue.component` and `issue.origin` are available
without parsing compiler output. The four error and warning properties still
return rendered text. `report.diagnostics` combines both error groups.
The API returns a `SlangReport` in memory. Only the CLI writes YAML.
With `SlangOptions(local_only=True)`, use `report.visible_issues` to display
diagnostics for the root package and global failures. `report.issues`,
`report.diagnostics` and `report.failed` still cover the whole compilation.
