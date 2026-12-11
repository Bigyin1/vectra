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
Declare include search paths with `incdirs` in a File Set or a selector case.
The selected File Sets and matching cases contribute their listed directories.
Omitting `incdirs` is equivalent to an empty list. Use `vlibs` for tool-side
Verilog library lookup.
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

Dependency inputs precede their consumers. Within a component, Vectra
sorts files that declare SystemVerilog packages by their direct package references.
It uses the original package positions and moves a package earlier when an
earlier input references it. References in every conditional preprocessor
branch contribute to the ordering, regardless of the active defines. A cycle
across those references is reported as an error. Other inputs keep their
relative order. Set the order in `add` for dependencies introduced through
textual includes.

To compile a header as an input, list its file path or a matching glob in
`add`.
List macro headers before the inputs that use them. If a package reorder
would move a file across an explicitly listed header with a macro definition
or undefinition, Vectra keeps the declared order and reports a warning.

```yaml
filesets:
  rtl:
    add: [defines.svh, types_pkg.sv, aliases.svh, top.sv]

targets:
  default: {filesets: [rtl]}
```

The flow selects the compilation unit mode when invoking the EDA tool.
For a hand-ordered single unit, pass `single_unit=True` to `source_list`,
`RtlPackage.sources`, or `testbench_sources`. File Set expansion keeps
dependency components before their consumers and preserves the expanded
order within each component.

With the `slang` extra installed, validate the expanded inputs and their
selected tops using PySlang.

```python
from vectra.api.rtl import source_list
from vectra.api.single_unit import validate_single_unit

inputs = source_list(catalog, recipe, target="synth", single_unit=True)
report = validate_single_unit(inputs)
```

The report exposes `diagnostics`, `unused_files`, and `unused_vlibs`. Unused
inputs are suggestions for the selected tops and defines. Files can still be
needed by other targets. The check keeps macro and include inputs out of its
unused-source suggestions. See the [CLI check](cli.md#check-a-single-compilation-unit)
to validate from a shell.

To pass a smaller single-unit list to an EDA tool, call `narrow_single_unit`
with the resolved inputs. It validates the original list before removing
candidates, then returns a `SourceList` with the remaining files and Verilog
libraries in their original order.

```python
from vectra.api.rtl import source_list
from vectra.api.single_unit import narrow_single_unit

inputs = source_list(catalog, recipe, target="synth", single_unit=True)
tool_inputs = narrow_single_unit(inputs)
```

Vectra tries one batch of clearly unused module files and Verilog libraries.
It recompiles the reduced list and compares the active syntax, used
definitions, DPI exports, and diagnostics with the original compilation. A
difference keeps the original list and logs a warning. The reduction is
specific to the selected tops and defines. It preserves files with compiler
directives, package declarations, and include dependencies, plus the selected
compiler options.

Distinct paths can share a filename in compilation inputs or Verilog
libraries. Repeated paths appear once in the source list.

Declare design tops in `targets.<mode>.tops`. A hard macro or compiled memory
publishes one logical design top across the resolved `synth`, `fpga`, and
`verif` settings. Local simulation tops can be different. Libraries can omit
tops. Vectra validates declared tops against the selected local inputs.
