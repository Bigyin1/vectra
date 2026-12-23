# Checking RTL with Slang

[RTL quickstart](README.md) · [Configuration](../configuration.md) · [Compilation](compilation.md)

Use `slang` to elaborate the selected tops and write a diagnostic report.
Install `vectra-rtl[slang]` in the flow environment. It includes the CLI
dependencies. A flow registers the check with `add_slang_command(app)`.
Normal source generation and package sorting run without PySlang.

## Run the check

```sh
vectra-stub-rtl slang soc --recipe conanfile.py -t synth
vectra-stub-rtl slang -t sim --local-only --warnings
vectra-stub-rtl slang -t verif --compat-vcs -o build/verif.yaml
```

The command prepares the same ordered inputs as the flow, then runs one
compilation. Stub Flow registers `--exclude-macros` for its physical input policy.
Other flows can register their own filter with
`add_slang_command(app, resolver_option=("--filter", policy))`.

## Compiler options

| Option | Effect |
| --- | --- |
| `--timescale 1ns/1ps` | Default for units without a timescale. Pass `none` to disable it. |
| `--compat-vcs` | Enable Slang's VCS compatibility mode. |
| `--warnings` | Enable `-Wextra`. The default is `-Wnone`. |
| `--local-only` | Hide diagnostics attributed to dependencies. Their errors still count. |
| `--tool-cwd DIR` | Search this directory before `incdirs`. Defaults to the current directory. |
| `--local-includes` | Search beside the including file instead of the tool working directory. |
| `--slang-arg=FLAG` | Repeat for additional compiler options, for example `--slang-arg=-GWIDTH=8`. |

## Validation rules

Pass a positional top or select a target with declared or discovered tops.
The check requires a readable local top and verifies that selected dependencies
supply their own declared tops. It never searches `vlibs` for a top.
Slang may accept file orders that other tools reject.

A matching [blackbox module](variants.md#leaf-models) or a module supplied
by an intentionally unselected File Set can explain an unresolved instance.
Explicit `exclude` entries do not suppress missing modules.
Put encrypted models in a separate `blackbox: true` File Set and avoid
direct includes so Slang does not parse their contents.

## Slang report

The check writes `.vectra/reports/slang.yaml` by default. Choose a different
path with `-o` or `--output`. The report records the selected target, tops,
options, ordered files, suppressed modules and timings.

Each finding has its own entry in `diagnostics`. Repeated errors keep their
individual locations. Only the terminal groups repeated messages.

```yaml
status: failed
summary: {errors: 1, warnings: 0}
diagnostics:
  - severity: error
    code: UnknownModule
    message: "unknown module 'fifo'"
    file: /project/rtl/top.sv
    line: 12
    column: 3
    component: demo/1.0
    origin: local
warnings_omitted: 0
```

`summary` and the exit status cover the entire check, including diagnostics
hidden by `--local-only`. The report keeps all visible errors. With `--warnings`,
[diagnostics.max_items](../configuration.md#diagnostics) limits the total number
of visible warnings saved. `warnings_omitted` counts those beyond this limit.

With `--log-level debug`, the report keeps all visible warnings and adds File Set
boundaries, package moves and include events. Use `--warnings` to enable
compiler warnings at any log level.

In Python, filter `report.visible_issues` by `issue.severity == "warning"`.
Use `issue.group` to distinguish `order_warnings` from `design_warnings`.
`report.issues` also includes diagnostics hidden by local filtering.
