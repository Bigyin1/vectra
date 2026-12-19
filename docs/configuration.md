# Project settings in `vectra.yaml`

[Documentation](README.md) · [CLI options](cli.md) · [RTL compilation](rtl/compilation.md)

The stub RTL CLI reads `vectra.yaml` in the invocation directory when
present. Select a different file with `--config PATH` before the subcommand.
Explicit `--log-level` and `--log-file` options take precedence regardless
of argument order. Relative paths start at the working directory.

Commit `vectra.yaml` alongside `conanfile.py` to share the project's defaults.
`--config` selects the root configuration for this run. Its
[ordering policy](rtl/compilation.md#sort-packages-only) applies to every dependency.
Each component declares its own File Sets in `sources.yaml`. Dependencies
can override [header discovery](rtl/compilation.md#include-search) for their own
files using `auto_incdirs` in `vectra.yaml` alongside `conanfile.py`.

## Defaults

An empty file is valid. These are the effective defaults in the stub RTL CLI.
Logging goes to the console unless you set `log_file`.

```yaml
log_level: warning
diagnostics:
  max_items: 12
  max_errors: null
  file_links: null
auto_incdirs: false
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

The CLI mirrors stderr to `log_file`. The Python API appends Vectra
log records during RTL resolution. Create the parent directory first.
See [logging](cli.md#logging) for levels and examples.

## Flow settings

Flows can add their own top-level fields to `vectra.yaml`. For example,
a flow can group its settings under a key of its choice.

```yaml
my_flow:
  simulator: xcelium
```

Read these fields through `config.model_extra` after `vectra_rtl.config.RtlConfig.load(path)`
or `vectra_config(ctx)`. The flow validates its own settings. Vectra still
rejects unknown fields inside `diagnostics` and `slang`.
A misspelled top-level key is treated as a flow setting.

## Diagnostics

| Setting | Effect |
| --- | --- |
| `diagnostics.max_items` | Bounds previews, examples per error group and selected [report lists](rtl/slang.md#slang-report). |
| `diagnostics.max_errors` | Limits displayed error groups, starting with input and ordering errors. `null` shows all. Raw compiler previews and API exceptions count individual errors. |
| `diagnostics.file_links` | Enables or disables editor links. `null` lets Vectra choose based on file logging. |
| `slang.warnings` | Enables compiler warnings independently of the log level. Package ordering warnings are separate. |
| `slang.local_only` | [Hides dependency diagnostics](rtl/slang.md#run-the-check). Dependency errors still fail the check. |

Both numeric limits require positive integers when set. Repeated errors
count once per group. Totals and the Python API retain all occurrences.

## RTL settings

- [Compilation](rtl/compilation.md) explains `single_unit`, `sort_packages`,
  `auto_incdirs`, `tool_cwd` and `slang.timescale`.
- [Slang](rtl/slang.md#compiler-options) covers `slang.compat_vcs` and
  `slang.args`. Use `slang.report` to set the CLI report path.
