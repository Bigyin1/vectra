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

When the selected target omits `tops`, Vectra uses the stems of selected
HDL files matching `tb_*`, `*_tb`, or `tb` in File Sets with top discovery.
The `testbench` File Set enables discovery by default. Other File Sets can
enable it with `discover_tops: true`. Matching is case-insensitive, and each
inferred top preserves the stem's original spelling. List tops explicitly
when the names differ from the filenames. Use `tops: []` to disable discovery
and supply a top when running a bench.

## Dependency targets

| Requested target | Request sent to each direct RTL dependency |
| --- | --- |
| `default` or a custom target | `default` |
| `lint`, `synth`, `fpga`, `verif` | Same target |
| `sim` | `verif` |

A component that falls back to `default` keeps forwarding the original
mode from the table. For example, a dependency without `verif` uses its
local `default` settings while still requesting `verif` from its dependencies.
A selected target's `dependency_targets` overrides the table by direct
dependency's Conan package name. In the example, `sim-trace` requests
`trace-model` from `demo.irq-router` and `default` from other dependencies.
Two different requests for the same dependency in one graph are an error.
Conan resolves the package graph and options independently.

Run `simulate -t sim-trace` to select this configuration. The short flag
`-t` is an alias for `--target`.

Sources and search paths can be overridden independently of the layout.

```yaml
filesets:
  rtl:
    add: [rtl, config_pkg.sv]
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
`exclude` also applies to explicit entries and skips excluded directories
during the scan. Use `add` globs that match an input path. An unmatched
`exclude` is allowed. Relative paths are based on the manifest directory.
Absolute paths, including shared storage, and
`${NAME}` substitutions are supported. Substitutions can come
from the process environment or the recipe's `source_variables_hook`.
Declare include directories in `incdirs` on the selected File Sets or
their matching cases. A File Set with no declaration contributes an empty
include path. The `ordering: full` setting can infer include
directories. Use `vlibs` for tool-side Verilog library lookup.
`exclude` also filters the paths contributed by `vlibs`, including entries
from matching cases. To exclude specific library files, list files or a glob
such as `vendor/*.v`. When a directory is passed as one entry, the EDA tool
searches that entire directory.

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

Dependency inputs precede their consumers. The default
[`ordering: packages` setting](single-unit.md#sort-packages-only) uses PySlang to
identify package imports and qualified names under the selected defines
and includes. Within each component, Vectra moves package files before
their users and preserves the relative order of other files. References
in inactive branches add no ordering constraints. Slang checks the result
even if all packages were already in order.

A literal header path or a matching glob in `add` contributes a
compilation input. In `ordering: full`, Vectra
can discover headers under directory entries such as `add: [rtl]`, select
a standalone header for a missing package or macro, and remove redundant
standalone occurrences of globbed headers. List a header by its literal path
to require standalone compilation.
List macro headers before their users. If a package move changes active
syntax or crosses a [compiler directive](single-unit.md#when-to-set-the-order-manually)
such as `timescale` or `default_nettype`, Vectra asks for an explicit order.

```yaml
filesets:
  rtl:
    add: [defines.svh, types_pkg.sv, aliases.svh, top.sv]

targets:
  default: {filesets: [rtl]}
```

Use `single_unit.ordering: none` in `.vectra.yaml` for the expanded `add`
order with validation. Set `single_unit: false` to skip validation as well.

With `ordering: full`, a glob with one match still leaves that file
free to move. Use a single-character set to match one exact filename.

```yaml
filesets:
  rtl:
    add: [top.sv, "rtl/[w]idth.sv", monitor.sv]
```

Here `[w]` matches only `w`. If `top.sv` needs a macro defined in
`rtl/width.sv`, Vectra can move that file before `top.sv`. The two literal
paths keep their relative order. Listing `rtl/width.sv` literally elsewhere
in the selected inputs also fixes its relative order. An existing literal
path containing brackets takes precedence over glob expansion.

The flow selects the compilation unit mode when invoking the EDA tool. See
[Single-unit RTL validation and narrowing](single-unit.md) for preserving a
hand-ordered list, checking it with PySlang, and narrowing it for an EDA tool.

Distinct paths can share a filename in compilation inputs or Verilog
libraries. Repeated paths appear once in the source list.

Declare design tops in `targets.<mode>.tops`. A hard macro or compiled memory
publishes one logical design top across the resolved `synth`, `fpga`, and
`verif` settings. Local simulation tops can be different. Libraries can omit
tops. Vectra validates declared tops against the selected local inputs.
Use `vlibs` for instance lookup. To use a library model as a top, list
the file explicitly in `add` and select the name in `tops`. Vectra never
searches `vlibs` to locate a top.
