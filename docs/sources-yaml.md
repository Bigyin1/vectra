# RTL source lists

Vectra builds an ordered list of HDL inputs for a selected use of an RTL
component. Conan resolves the exact component revisions and their options.
File Sets in `sources.yaml` select the sources from those components.

## Targets and discovery

| Target | Default File Sets | Target used for dependencies |
| --- | --- | --- |
| `synth` | `rtl` | `synth` |
| `fpga` | `rtl` | `fpga` |
| `sim` | `rtl`, `models`, `testbench` | `verif` |
| `verif` | `rtl`, `models` | `verif` |

The dependency rule applies recursively unless a target names an override.
Simulation resolves the local testbenches and defaults to the verification
representation of dependencies.

`rtl` discovers files under `rtl/` if it exists. Otherwise it searches the
recipe directory. It skips `models/`, `tb/`, and `testbench/`. The `models`
and `testbench` sets search `models/` and both `tb/` and `testbench/`,
respectively. Discovery is recursive and deterministic. It selects `.sv`
and `.v` files, plus headers in single-unit mode, and ignores generated and
VCS directories by default. A Soft IP with ordinary layout can omit
`sources.yaml` entirely.

A design with local models and benches can use the default File Sets and
declare its design top and simulation defines.

```yaml
targets:
  synth: {tops: [soc]}
  fpga: {tops: [soc]}
  sim: {defines: [SIMULATION]}
  verif: {tops: [soc], defines: [SIMULATION]}
```

When a target selects `testbench` and omits `tops`, Vectra looks for `tb_*`,
`*_tb`, and `tb` filenames in that File Set. The filename convention is
case-insensitive. Vectra reads the module or program declaration and prefers
a declaration matching the filename stem. If there is no match and the file
has exactly one eligible declaration, it uses that declaration. For any
other layout, or a filename with several equally plausible declarations,
list the desired tops explicitly. Use `sim.tops: []` to disable discovery
and supply a top when running a bench.

## Custom and default targets

A custom target can declare its own File Sets, defines, and tops, or
inherit from a local target using `extends`. Omitted fields inherit from
the parent, including its default File Sets. An explicit list or mapping
replaces the corresponding field in full. An empty list or mapping
clears the inherited value. Parents can themselves extend another target,
and built-in targets are available as parents even without a declaration.

A custom target without a parent selects `rtl` when it omits `filesets`.
Calling `source_list()`, `sources`, or `lint` without a target selects
`default`. If a manifest omits this target, its local settings come from
`synth`. The simulation command defaults to `sim`.

```yaml
targets:
  default:
    filesets: [rtl, models]
    tops: [soc]
  sim:
    defines: [SIMULATION]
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
A target also inherits its parent's explicit `dependency_targets` if it omits
that field. With a standard target
such as `sim`, a dependency that declares the requested `verif` uses it.
A dependency without that declaration uses its own `default` for local inputs
and still passes `verif` on to its dependencies. Explicit overrides apply at
each level. A request for an unknown custom target or two different requests
for one dependency are errors. Conan still resolves the same package graph
and options.

Run `simulate --target sim-trace` to select this configuration.

Sources and search paths can be overridden independently of the layout.

```yaml
filesets:
  rtl:
    discover: [rtl]
    add: [config_pkg.sv]
    exclude: [rtl/legacy]
    incdirs: [include]
  fpga-io:
    discover: [board]
    vlibs: [vendor/cells.v]
targets:
  fpga: {filesets: [rtl, fpga-io], tops: [soc], defines: [FPGA]}
```

`discover` replaces a File Set's default search and accepts an ordered mix
of directories, files, and globs. `discover: []` disables the search.
`add` appends inputs and `exclude` removes matches afterwards. Relative
paths are based on the manifest directory. Absolute paths, including shared
storage, and `${NAME}` substitutions are supported. Substitutions can come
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
    discover: [rtl/common]
    select:
      - {conan_option: variant, equals: small, add: [rtl/small]}
      - {conan_option: variant, equals: performance, add: [rtl/performance]}
```

A technology library can declare a `tracks` Conan option so the graph uses
one track count consistently. Conan distinguishes the configurations by
package ID. The same recipe and source tree can serve both configurations,
including for a library whose HDL lives in Git or on shared storage. File
Set selectors can use this option and the EDA vendor supplied by the flow.

```yaml
filesets:
  models:
    discover: [models/common]
    select:
      - {conan_option: tracks, equals: "7", add: [models/7t]}
      - {conan_option: tracks, equals: "9", add: [models/9t]}
      - {context: eda_vendor, equals: cadence, add: [models/cadence]}
      - {context: eda_vendor, equals: synopsys, add: [models/synopsys]}
```

Every option or context field used by a selected File Set must have a matching
selector. Matches for independent fields are applied together. At most one
match may replace `discover`. Quote values such as `"7"` to match their
string representation in Conan. EDA vendor names are project-defined
strings. The same context is available throughout one resolution and
does not affect Conan package identity.
Keep the Conan profile or the recipe defaults that select component options
with the flow configuration. The Conan lockfile pins recipe revisions.

```python
from vectra.api.rtl import BuildContext, source_list

sources = source_list(catalog, recipe, target="verif", context=BuildContext(eda_vendor="cadence"))
```

Use `sources --target verif --eda-vendor cadence` in the stub CLI to inspect
the YAML report. `testbench_sources(catalog, recipe)` defaults to `sim` and
returns one entry per local bench top.

## Compilation order and tops

Dependency inputs precede their consumers. Within a component, literal
SystemVerilog package references order providers before their users. Other
inputs retain their order where possible. Set `single_unit: true` in the
root project's manifest to compile `.svh` and `.vh` headers found in the
selected source directories, including those of dependencies. Use
`exclude` to omit a header. Headers without package declarations begin
each component block. Headers that declare packages follow the package
dependency order. Outside single-unit mode, compiling a header requires
selecting the file directly by path or glob. Vectra deduplicates paths and
include directories in order.

Duplicate unconditional module and package definitions are errors. Resolve
these using File Set selection or exclusions. The scanner preserves extern
and marked blackbox declarations and leaves preprocessor-dependent resolution
to the tool.

Declare design tops in `targets.<mode>.tops`. A hard macro or compiled memory
publishes one logical design top, shared by its declared `synth`, `fpga`,
and `verif` tops. Local simulation tops can be different. Libraries can
omit tops. Vectra validates declared tops against the selected local inputs.

## Migrating an existing manifest

Move the common source paths and include and library paths into `filesets.rtl`.
Move model and bench inputs into `filesets.models` and `filesets.testbench`.
Create custom File Sets for alternative file lists and reference them from
the targets that need them. Move defines and tops into those targets.
The built-in names for synthesis and verification are `synth` and `verif`.
Publish an updated component before resolving it from another project.
