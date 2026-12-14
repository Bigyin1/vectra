# RTL source lists

Vectra builds an ordered list of HDL inputs for a selected use of an RTL
component. Conan resolves the exact component revisions and their options.
File Sets in `sources.yaml` select the sources from those components.

## Targets and File Sets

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
  sim: {filesets: [rtl, models, testbench], defines: [SIMULATION]}
  sim-trace:
    filesets: [rtl, models, testbench]
    defines: [SIMULATION]
    tops: [soc_trace_tb]
    dependency_targets:
      demo.irq-router: trace-model
```

Omitting the target selects `default`. If a standard target is missing,
Vectra uses the component's complete `default` definition. If there is no
`default` definition either, the component contributes no local inputs
from the manifest. An unknown custom target is an error.

When the target omits `tops`, Vectra discovers testbenches in the `testbench`
File Set and other File Sets with `discover_tops: true`. By default, it
matches `tb`, `tb_*` and `*_tb` against the filename without its directory or
extension. Matching ignores case and preserves the spelling of the top.

Each component sets its own `testbench_patterns` at the top level of
`sources.yaml`. The list replaces the defaults for that component only.
This example finds `Bus_Test.sv` and `check01.v` in `tb/`.

```yaml
testbench_patterns: ["*_test", "check??"]
filesets:
  testbench: {add: [tb]}
targets:
  sim: {filesets: [testbench]}
```

An empty pattern list disables discovery for this component. Explicit
`tops` take priority, including `tops: []` to disable it for one target.
Use explicit tops when module names differ from filenames.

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
`trace-model` from `demo.irq-router` and `default` from other dependencies.
Run `simulate -t sim-trace` to select this configuration. The short flag
`-t` is an alias for `--target`.

### Root overrides

An explicit entry in the root's selected `dependency_targets` takes priority
on every path to that package. The root can name direct or transitive RTL
dependencies. Other components request targets for their direct dependencies.
Without an explicit root entry, conflicting requests still fail. For example,
writing `demo.stdlib: default` explicitly selects `default` for all consumers.
Omitting the entry leaves the usual conflict check in place.

```yaml
targets:
  synth:
    filesets: [rtl]
    dependency_targets:
      demo.cpu: synth
      demo.stdlib: fpga
```

Here Vectra selects `fpga` for `demo.stdlib` even if `demo.cpu` requests
`synth`. If `demo.stdlib` lacks `fpga`, it uses its local `default` and
still requests `fpga` downstream. The usual direct overrides apply there.

Vectra warns about differing requests and records them in the
[resolution reports](cli.md#resolution-reports), even when both names would
resolve to the same local `default`. This difference alone does not establish
a design incompatibility. Unknown packages and unknown selected custom targets
still fail. An override cannot restore excluded macros or change Conan options
or versions.

## Source paths

Sources and search paths can be overridden independently of the layout.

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
`${NAME}` substitutions are supported. Substitutions can come
from the process environment or the recipe's `source_variables_hook`.
Declare `incdirs` on selected File Sets or their matching cases. By default
these are the only include directories Vectra passes to the tool. To also
search the whole tree of each selected RTL package, enable
[`auto_incdirs`](single-unit.md#include-search) in `vectra.yaml`.
For an include such as `"bus/defs.svh"`, declare the parent of `bus` in
`incdirs` if it contains no headers of its own.

Use `vlibs` for tool-side Verilog library lookup.
`exclude` also filters the paths contributed by `vlibs`, including entries
from matching cases. To exclude specific library files, list files or a glob
such as `vendor/*.v`. When a directory is passed as one entry, the EDA tool
searches that entire directory.

### Leaf models

Use `blackbox: true` for self-contained models such as a large collection of
SRAMs. The EDA tool still gets every selected file and library. PySlang skips
the model bodies during ordering, checking and narrowing.

```yaml
filesets:
  rtl: {add: [rtl]}
  memories:
    blackbox: true
    add: ["mem/*.sv"]
    vlibs: [rom.v, banks]
    modules: ["SRAM_*", "ROM_?", "BANK_[0-3]", fixed_ram]
targets:
  sim: {filesets: [rtl, memories], tops: [soc]}
```

For both `blackbox` and `encrypted`, `modules` accepts exact names and
case-sensitive shell globs. Vectra matches full module names reported missing
by PySlang. It never infers names from paths. Use narrow patterns, since
a broad pattern can hide typos anywhere in the design. Leaving `modules`
empty keeps unknown-module errors visible. A File Set contributes its names
only if at least one source or library remains after selection and exclusions.

A dependency may supply its own declared top through a matching `modules`
entry. The root top still needs readable RTL. PySlang cannot check ports,
parameters or internals of skipped modules. Keep their files out of textual
includes and ordinary library search paths.

With `narrow: true`, Vectra can remove a whole leaf File Set when none of
its declared modules are needed. List **every** module the set provides.
One matching name retains all its files and libraries. Use separate File Sets
for independently removable memory families. Omit `modules` to always keep a set.
Vectra keeps the component's include directories and can still narrow ordinary
RTL. Choose one flag per File Set. Use `blackbox` only for self-contained models.

### Encrypted models

Put encrypted sources and libraries in their own File Set. The flag applies
to all selected `add` and `vlibs` paths, including those from `select` cases.

```yaml
filesets:
  rtl:
    add: [top.sv]
  cells:
    encrypted: true
    add: [vendor/secure.sv]
    vlibs: [vendor/bundle.v, vendor/models]
    modules: [secure_cell]  # optional
targets:
  default: {filesets: [rtl, cells], tops: [top]}
```

The tool receives the original sources, library files (`-v`) and library
directories (`-y`). Vectra expands paths without parsing encrypted models
and omits them from PySlang. When looking up missing modules, Vectra also
skips encrypted paths removed by `exclude` or declared in unselected File Sets.

Keep the top in readable RTL. Avoid textually
including encrypted files from readable code, since an explicit
`` `include `` can bypass input filtering.

The [module name and glob rules](#leaf-models) also apply to encrypted models.

[Narrowing](single-unit.md#narrow-a-list) retains all inputs of the component
that supplies encrypted models. Disable narrowing if those models reference
other components whose inputs might otherwise be removed.

## Conan options and build context

A configurable CPU can declare an option on its Conan recipe.

```python
options = {"variant": ["small", "performance"]}
default_options = {"variant": "performance"}
```

```yaml
filesets:
  rtl:
    add: [rtl/common]
    select:
      - conan_option: variant
        cases:
          small: {add: [rtl/small]}
          performance: {add: [rtl/performance]}

targets:
  default: {filesets: [rtl]}
```

For example a technology library can declare a `tracks` Conan option so the graph uses
one track count consistently. Conan distinguishes the configurations by
package ID. The same recipe and source tree can serve both configurations,
including for a library whose HDL lives in Git or on shared storage. File
Set selectors can also use options supplied by the flow.

```yaml
filesets:
  models:
    add: [models/common]
    select:
      - conan_option: tracks
        cases:
          "3": {add: [models/3t]}
          "4": {add: [models/4t]}
      - context: eda_vendor
        cases:
          default: {add: [models/generic]}
          cadence: {add: [models/cadence]}
          synopsys: {add: [models/synopsys]}
      - context: simulation_mode
        cases:
          default: {}
          gate: {add: [models/timing]}

targets:
  verif: {filesets: [models]}
```

Each group selects one Conan option or context field and requires a matching
case. Vectra applies the chosen cases in the order of the groups in `select`.
Within one File Set, put all cases for the same option or context field in one
group. Reuse an identical selector list across File Sets with a YAML anchor.

```yaml
filesets:
  rtl:
    add: [rtl]
    select: &vendor_models
      - context: eda_vendor
        cases:
          default: {}
          cadence: {vlibs: [models/cadence]}
  testbench:
    add: [tb]
    select: *vendor_models

targets:
  synth: {filesets: [rtl]}
  sim: {filesets: [rtl, testbench]}
```

Use an empty case `{}` when a value needs no changes. Quote values such as
`"4"` to match their string representation in Conan.

The flow defines context option names, allowed values, and any CLI defaults.
Every selected File Set in the graph receives the same context. If the flow
omits an option, a selector uses its `default` case when declared or reports
the missing option. A supplied value must match a case in each selected File
Set that uses the option. Context selection leaves Conan package IDs unchanged.

Keep the Conan profile or the recipe defaults that select component options
with the flow configuration. The Conan lockfile pins recipe revisions.

```python
from vectra.api.rtl import BuildContext, source_list

context = BuildContext(eda_vendor="cadence", simulation_mode="gate")
sources = source_list(catalog, recipe, target="verif", context=context)
```

The stub flow exposes `eda_vendor` as a group option. Run
`vectra-stub-rtl --eda-vendor cadence compile-inputs -t verif` to print the
selected inputs and the context the flow supplied. See the
[CLI reference](cli.md#register-the-commands-in-a-flow) to add options to a flow.
`testbench_sources(catalog, recipe)` defaults to `sim` and
returns one entry per local bench top.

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

Here `defines.svh` compiles first. Vectra then [sorts all package files](single-unit.md#sort-packages-only)
in `rtl` together, including packages from both the directory and the glob.
They compile before `aliases.svh` and the remaining RTL sources. To compile
a package in a header, add the header or a matching glob to `add`. Headers
under `include` are available for textual inclusion.

By default, each File Set contributes one sortable group. This includes
explicit paths and additions from matching `select` cases. Other files retain
their relative order. Each path appears once in the first File Set that
selects it. Distinct paths can share a filename. The root project sets the
ordering policy for all dependencies.

Declare design tops in `targets.<mode>.tops`. A hard macro or compiled memory
publishes one logical design top across the resolved `synth`, `fpga`, and
`verif` settings. Local simulation tops can be different. Libraries can omit
tops. A positional top replaces the target's suggestions for that run.
Vectra checks active module and program declarations after preprocessing
and package ordering, including with `ordering: none`. Each selected top
must belong to the component that selected it. An included or macro-generated
declaration counts toward the input that introduced it. Source generation
allows the tool to supply required parameters. The separate
[validation step](single-unit.md#validate-a-list) needs parameter defaults.

Use `vlibs` for instance lookup. To use a readable library model as a top, list
the file explicitly in `add` and select the name in `tops`. Vectra never
searches `vlibs` to locate a top.
