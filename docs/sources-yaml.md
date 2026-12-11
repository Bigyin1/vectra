# RTL source lists

Vectra builds an ordered list of HDL inputs for a selected use of an RTL
component. Conan resolves the exact component revisions and their options.
File Sets in `sources.yaml` select the sources from those components.

## Targets and File Sets

| Target | Default File Sets | Target used for dependencies |
| --- | --- | --- |
| `default` | `rtl` | `default` |
| `lint` | `rtl` | `lint` |
| `synth` | `rtl` | `synth` |
| `fpga` | `rtl` | `fpga` |
| `sim` | `rtl`, `models`, `testbench` | `verif` |
| `verif` | `rtl`, `models` | `verif` |

The dependency rule applies recursively unless a target names an override.
Simulation resolves the local testbenches and defaults to the verification
representation of dependencies.

Declare source paths with `add`. A File Set with no paths contributes no
sources. A design with local models and benches can use the standard File
Set names and declare its design top and simulation defines.

```yaml
filesets:
  rtl: {add: [rtl]}
  models: {add: [vendor/models]}
  testbench: {add: [tb]}

targets:
  synth: {tops: [soc]}
  fpga: {tops: [soc]}
  sim: {defines: [SIMULATION]}
  verif: {tops: [soc], defines: [SIMULATION]}
```

When a target's effective `tops` is unset, Vectra uses the stems of selected
HDL files matching `tb_*`, `*_tb`, or `tb` in File Sets with top discovery.
Set `discover_tops: true` to enable it for a custom File Set. The
`testbench` File Set enables it by default and accepts `discover_tops: false`.
Matching is case-insensitive and each inferred top preserves the stem's
original spelling. The EDA tool resolves inferred tops against the HDL
declarations. List the tops explicitly when their names differ from the
stems or the filenames use a different convention. Set `sim.tops: null` to
clear inherited tops and enable discovery. Use `sim.tops: []` to disable
discovery and supply a top when running a bench.

## Custom and default targets

Standard and custom targets inherit from `default` unless they specify
another parent with `extends`. The `default` target has no implicit parent.
Set `extends: null` on a target to start without a parent. Parents can
extend other targets, including built-in targets without a declaration.

Omitted fields inherit from the parent. A child merges `defines` by macro
name and `dependency_targets` by package name, with the child's value
taking precedence. An explicit empty list or mapping clears the inherited
value. An explicit `filesets` or `tops` list replaces the inherited list.
When a target has no effective `filesets` list,
built-in targets use the File Sets in the table and custom targets use `rtl`.
Targets inherit a `filesets` list declared on `default`. The table's `rtl`
fallback for `default` applies only to `default` itself. An explicit parent
such as `sim` can also supply its built-in composition.

Calling `source_list()` or `compile-inputs` without a target selects `default`.
The stub RTL commands `lint` and `simulate` select `lint` and `sim` respectively.

```yaml
targets:
  default:
    tops: [soc]
  lint:
    defines: [LINT]
  sim:
    defines: [SIMULATION]
    tops: null
  sim-trace:
    extends: sim
    tops: [soc_trace_tb]
    dependency_targets:
      demo.irq-router: trace-model
```

`dependency_targets` maps each direct RTL dependency's Conan package name
to a target in that package. In this example `demo.irq-router` declares
`trace-model` in its own manifest. Other dependencies receive their
`default` target, the convention for custom targets. The selected target name
determines this convention, independent of any parent named in `extends`.
With a standard target
such as `sim`, a dependency that declares the requested `verif` uses it.
A dependency without that declaration uses its own `default` for local inputs
and still passes `verif` on to its dependencies. Explicit overrides apply at
each level. A request for an unknown custom target or two different requests
for one dependency are errors. Conan still resolves the same package graph
and options.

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
When `incdirs` is omitted, paths are inferred from selected `.svh` and
`.vh` headers. An explicit `incdirs` list supplies the include paths for
that File Set. Use `vlibs` for tool-side Verilog library lookup.

## Conan options and EDA context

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
```

For example a technology library can declare a `tracks` Conan option so the graph uses
one track count consistently. Conan distinguishes the configurations by
package ID. The same recipe and source tree can serve both configurations,
including for a library whose HDL lives in Git or on shared storage. File
Set selectors can use this option and the EDA vendor supplied by the flow.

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
```

Each group selects one Conan option or context field and requires a matching
case. Vectra applies the chosen cases in the order of the groups in `select`.
Use an empty case `{}` when a value needs no changes. Quote values such as
`"4"` to match their string representation in Conan. EDA vendor names are
project-defined strings. If the flow omits the vendor, an `eda_vendor` selector
uses its `default` case when defined. A selector without a `default` case
requires a vendor. An explicit vendor must match a case in each selected File
Set that uses this selector. The same context is available throughout one
resolution and does not affect Conan package identity.
Keep the Conan profile or the recipe defaults that select component options
with the flow configuration. The Conan lockfile pins recipe revisions.

```python
from vectra.api.rtl import BuildContext, source_list

sources = source_list(catalog, recipe, target="verif", context=BuildContext(eda_vendor="cadence"))
```

Use `compile-inputs --target verif --eda-vendor cadence` in the stub CLI to inspect
the YAML report. See the [CLI reference](cli.md#recipe-commands) for command
options. Shell completion suggests EDA vendor names from the local
manifest's `eda_vendor` cases and falls back to suggestions for `cadence` and
`synopsys` when those selectors are absent.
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
`add`. Vectra can infer `incdirs` from headers found in listed directories.
List macro headers before the inputs that use them. If a package reorder
would move a file across an explicitly listed header with a macro definition
or undefinition, Vectra keeps the declared order and reports a warning.

```yaml
filesets:
  rtl:
    add: [defines.svh, types_pkg.sv, aliases.svh, top.sv]
```

The flow selects the compilation unit mode when invoking the EDA tool.

Distinct paths can share a filename in compilation inputs or Verilog
libraries. Repeated paths appear once in the source list.

Declare design tops in `targets.<mode>.tops`. A hard macro or compiled memory
publishes one logical design top across the resolved `synth`, `fpga`, and
`verif` settings. Local simulation tops can be different. Libraries can omit
tops. Vectra validates declared tops against the selected local inputs.
