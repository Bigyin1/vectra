# `sources.yaml` reference

[RTL quickstart](README.md) · [JSON schema](../../schemas/sources.schema.json)

Use one `sources.yaml` per RTL component. Put it beside the Git-backed
recipe or under `rtl/` for packaged models. Conan resolves component
versions and options. The manifest selects which files each component
contributes to a tool invocation.

## Compilation settings

| Root key | Default | Scope |
| --- | --- | --- |
| `sort_packages` | `true` | [Order package files by import](compilation.md#sort-packages-only) within each File Set across the design |
| `single_unit` | `true` | One compilation unit for the design |
| `auto_incdirs` | `false` | [Discover header directories](compilation.md#include-search) per component. Dependencies can override the root value. |

## Targets and File Sets

A **File Set** groups related inputs, such as models or testbenches.
A **target** chooses an ordered list of File Sets for one use of the component.

Declare each target's File Sets, defines, and tops directly. A target with
no `filesets` contributes no local HDL inputs. Shared files can be listed
once in a File Set and selected by any number of targets.

```yaml
filesets:
  rtl: {add: [rtl]}
  models: {add: [vendor/models]}
  testbench: {add: [tb]}

targets:
  default: {filesets: [rtl], tops: [soc]}
  synth: {filesets: [rtl], tops: [soc]}
  verif: {filesets: [rtl, models], tops: [soc]}
  sim:
    filesets: [rtl, models, testbench]
    defines: [SIMULATION]
    tops: {from: [testbench]}
  sim-trace:
    filesets: [rtl, models, testbench]
    defines: [SIMULATION]
    tops: [soc_trace_tb]
    dependency_targets:
      irq-router: trace-model
```

Omitting the target selects `default`. If a standard target is missing,
Vectra uses the component's complete `default` definition. If there is no
`default` definition either, the component contributes no local inputs
from the manifest. An unknown custom target is an error.

## Testbench discovery

Use `tops: [fifo_tb, uart_tb]` for explicit names or `tops: {from: [tb]}`
to discover tops in a File Set. Each target controls its own search.
Omitting `tops` or setting `tops: []` selects no tops. File Set names have
no special meaning.

```yaml
filesets:
  rtl: {add: [rtl]}
  tb: {add: [tb], exclude: [tb/tb_helpers.sv]}
  extra: {add: [checks]}
targets:
  sim:
    filesets: [rtl, tb, extra]
    tops:
      from: [tb, extra]
      patterns: ["*_test", "check??"]
```

This example finds `Bus_Test.sv` and `check01.v`. Every File Set in `from`
must belong to the target. Vectra matches the stems of selected `.sv` and
`.v` files after applying `select` and `exclude`. It skips headers, libraries
and blackbox File Sets. Names follow the order of `from`, then file order,
with duplicates removed. The compilation order still follows `filesets`.

The default patterns are `tb`, `tb_*` and `*_tb`. Matching ignores case
and preserves the spelling of the filename. Use explicit tops when module
names differ from filenames. A positional top overrides either form and
keeps the same files and defines.

In the stub flow, `simulate` selects all local tops in `sim`. Use
`simulate fifo_tb` for one run or `simulate -t sim-trace` for another
configuration. Simulation requires a declared target and at least one top.
If the project only declares `default`, select it explicitly with `-t default`.
Dependency tops never become simulation runs for the root project.

## Dependency targets

| Requested target | Request sent to each direct RTL dependency |
| --- | --- |
| `default` or a custom target | `default` |
| `lint`, `synth`, `fpga`, `verif` | Same target |
| `sim` | `verif` |

A component that falls back to `default` keeps forwarding the original
mode from the table. For example, a dependency without `verif` uses its
local `default` settings while still requesting `verif` from its dependencies.
Use `dependency_targets` to override the table by Conan package name.
In the example, `sim-trace` requests
`trace-model` from `irq-router` and `default` from other dependencies.
Run `simulate -t sim-trace` to select this configuration. The short flag
`-t` is an alias for `--target`.

### Root overrides

An explicit entry in the root's selected `dependency_targets` takes priority
on every path to that package. The root can name direct or transitive RTL
dependencies. Other components request targets for their direct dependencies.
Without an explicit root entry, conflicting requests still fail. For example,
writing `stdlib: default` explicitly selects `default` for all consumers.
Omitting the entry leaves the usual conflict check in place.

```yaml
targets:
  synth:
    filesets: [rtl]
    dependency_targets:
      demo-cpu--rtl: synth
      stdlib: fpga
```

Here Vectra selects `fpga` for `stdlib` even if `demo-cpu--rtl` requests
`synth`. If `stdlib` lacks `fpga`, it uses its local `default` and
still requests `fpga` downstream. The usual direct overrides apply there.

Vectra warns about differing requests and records them in the
[Slang report](slang.md#slang-report), even when both names would
resolve to the same local `default`. This difference alone does not establish
a design incompatibility. Unknown packages and unknown selected custom targets
still fail. An override cannot restore excluded macros or change Conan options
or versions.

## Source paths

Each File Set can supply compilation inputs, include directories and libraries.

```yaml
filesets:
  rtl:
    add: [config_pkg.sv, rtl]
    exclude: [rtl/unused]
    incdirs: [include]
  fpga-io:
    add: [board]
    vlibs: [vendor/cells.v]
targets:
  fpga: {filesets: [rtl, fpga-io], tops: [soc], defines: [FPGA]}
```

### Paths and include directories

`add` accepts an ordered mix of directories, files, and glob patterns.
Listed directories are scanned recursively for `.sv` and `.v` files.
Directory and glob discovery in a Git checkout skips paths ignored by
`.gitignore`. Use an explicit file path in `add` to include an ignored file.
`exclude` filters the candidates from `add` and `vlibs` in memory, including
explicit files. It never starts a filesystem search. A directory match
excludes its descendants. For example, `*.sv` matches files at the
manifest root, `rtl/*.sv` matches files directly under `rtl`, and
`**/debug.sv` matches at any depth. An unmatched `exclude` is allowed.
Use `add` globs that match an input path. Relative paths are based on the
manifest directory.
Absolute paths, including shared storage, and
`${NAME}` substitutions are supported. The [source variables hook](../api/recipes.md#rtlrecipe)
can override environment variables for a single package. Working and editable
packages use the recipe hook. Published packages use the consumer's reader hook.
Declare `incdirs` on selected File Sets or their matching cases. By default
these are the only include directories Vectra passes to the tool. To also
search the whole tree of each selected RTL package, enable
[`auto_incdirs`](compilation.md#include-search) in `sources.yaml`.
For an include such as `"bus/defs.svh"`, declare the parent of `bus` in
`incdirs` if it contains no headers of its own.

Use `vlibs` for tool-side Verilog library lookup.
`exclude` also filters the paths contributed by `vlibs`, including entries
from matching cases. To exclude specific library files, list files or a glob
such as `vendor/*.v`. When a directory is passed as one entry, the EDA tool
searches that entire directory.

See [conditional inputs and models](variants.md) for `select` and `blackbox` examples.

## Compilation order and tops

Dependency inputs precede their consumers. Each target lists its File Sets in
compilation order. Use separate File Sets to enforce an ordering boundary.

```yaml
filesets:
  prelude: {add: [defines.svh]}
  rtl:
    add: [aliases.svh, rtl, "packages/*.sv"]
    incdirs: [include]
targets:
  default: {filesets: [prelude, rtl]}
```

Here `defines.svh` compiles first. Vectra then [sorts all package files](compilation.md#sort-packages-only)
in `rtl` together, including packages from both the directory and the glob.
They compile before `aliases.svh` and the remaining RTL sources. To compile
a package in a header, add the header or a matching glob to `add`. Headers
under `include` are available for textual inclusion.

By default, each File Set contributes one sortable group. This includes
explicit paths and additions from matching `select` cases. Other files retain
their relative order. Each path appears once in the first File Set that
selects it. Distinct paths can share a filename. The root project sets the
ordering policy for all dependencies.

### Design tops

Declare design tops in `targets.<mode>.tops`. A hard macro or compiled memory
publishes one explicitly named design top across the resolved `synth`,
`fpga`, and `verif` settings. Filename discovery does not supply a release top.
Local simulation tops can be different. Libraries can omit tops.
A positional top replaces the target's suggestions for that run.
Source generation selects top names without inspecting HDL declarations.
The [optional Slang check](slang.md#validation-rules) validates ownership
and elaboration using the final list.

Use `vlibs` for instance lookup. To use a readable library model as a top, list
the file explicitly in `add` and select the name in `tops`. Vectra never
searches `vlibs` to locate a top.
