# RTL source lists

Vectra builds an ordered list of HDL inputs for a selected use of an RTL
component. Conan resolves the exact component revisions and their options.
File Sets in `sources.yaml` select the sources from those components.

## Targets and discovery

| Target | Default File Sets | Target used for dependencies |
| --- | --- | --- |
| `synthesis` | `rtl` | `synthesis` |
| `fpga` | `rtl` | `fpga` |
| `sim` | `rtl`, `models`, `testbench` | `verify` |
| `verify` | `rtl`, `models` | `verify` |

The dependency rule applies recursively. Simulation resolves the local
testbenches and uses the verification representation of each dependency.

`rtl` discovers files under `rtl/` if it exists. Otherwise it searches the
recipe directory. It skips `models/`, `tb/`, and `testbench/`. The `models`
and `testbench` sets search `models/` and both `tb/` and `testbench/`,
respectively. Discovery is recursive and deterministic. It selects `.sv`
and `.v` files and ignores generated and VCS directories by default. A Soft
IP with ordinary layout can omit `sources.yaml` entirely.

A design with local models and benches can use the default File Sets and
declare its design top and simulation defines.

```yaml
targets:
  synthesis: {tops: [soc]}
  fpga: {tops: [soc]}
  sim: {defines: [SIMULATION]}
  verify: {tops: [soc], defines: [SIMULATION]}
```

With `sim.tops` omitted, Vectra looks for `tb_*`, `*_tb`, and `tb` filenames
in the selected `testbench` File Set. The filename convention is
case-insensitive. Vectra reads the module or program declaration and prefers
a declaration matching the filename stem. If there is no match and the file
has exactly one eligible declaration, it uses that declaration. For any
other layout, or a filename with several equally plausible declarations,
list the desired tops explicitly. Use `sim.tops: []` to disable discovery
and supply a top when running a bench.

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

sources = source_list(catalog, recipe, target="verify", context=BuildContext(eda_vendor="cadence"))
```

Use `sources --target verify --eda-vendor cadence` in the stub CLI to inspect
the YAML report. The API requires a target. `testbench_sources(catalog, recipe)`
always uses `sim` and returns one entry per local bench top.

## Compilation order and tops

Dependency inputs precede their consumers. Within a component, literal
SystemVerilog package references order providers before their users. Other
inputs retain their order where possible. With `single_unit: true`, selected
headers that do not declare packages begin each component block. A directory
search can discover include directories without adding headers to the
compilation inputs. List a header explicitly or select it with a glob to
compile it. Vectra deduplicates paths and include directories in order.

Duplicate unconditional module and package definitions are errors. Resolve
these using File Set selection or exclusions. The scanner preserves extern
and marked blackbox declarations and leaves preprocessor-dependent resolution
to the tool.

Declare design tops in `targets.<mode>.tops`. A hard macro or compiled memory
publishes one logical design top, shared by its declared `synthesis`, `fpga`,
and `verify` tops. Local simulation tops can be different. Libraries can
omit tops. Vectra validates declared tops against the selected local inputs.

## Migrating an existing manifest

Move the common source paths and include and library paths into `filesets.rtl`.
Move model and bench inputs into `filesets.models` and `filesets.testbench`.
Create custom File Sets for alternative file lists and reference them from
one of the four standard targets. Move defines and tops into the targets
that use them. The old manifest and RTL release metadata are rejected, so
publish an updated component before resolving it from another project.
