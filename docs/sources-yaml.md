# RTL source lists

`sources.yaml` groups files into File Sets. Each target picks the sets to
compile, in order. See the [SoC example](../examples/projects/soc/rtl/sources.yaml)
and [editor schema](../schemas/sources.schema.json).

## Targets and File Sets

```yaml
filesets:
  rtl:
    add: [rtl]
    exclude: [rtl/unused]
    incdirs: [include]
  testbench: {add: [tb]}

targets:
  synth: {filesets: [rtl], tops: [soc]}
  sim:
    filesets: [rtl, testbench]
    defines: [SIMULATION]
    tops: [soc_tb]
```

- Declare only the targets you use. With one target, `vectra rtl sources`
  and `vectra slang` select it automatically. With several, pass `-t NAME`.
  Simulation commands request `sim` unless you pass another target.
- Use `-t sim` in this example to include the testbench. Add
  [`--dev`](cli.md#development-dependencies) for verification packages.
- **List tops explicitly.** Simulation and Slang need a top. A positional
  top overrides `tops` for one run. File list export works without one.
- Each target is complete. A target with no `filesets` adds no local files.

## RTL settings

Two settings apply across targets.

- **`sort_packages`** defaults to `true`. Within each File Set, Vectra puts
  SystemVerilog packages first and orders them by explicit `import` statements.
  Other files keep their relative order. A cycle or duplicate package across
  files triggers a warning and preserves the original File Set order.
  Set `sort_packages: false` for manual ordering.
- **`auto_incdirs`** defaults to `false`. When enabled, Vectra appends directories
  containing `.h`, `.vh` or `.svh` files after the explicit `incdirs`.
  Each RTL dependency can override discovery in its own manifest.

Vectra keeps the first occurrence of each file and never moves files between
File Sets. The scanner skips preprocessing and cannot infer dependencies from
`pkg::type_t`. Put required definitions in an earlier File Set.

Put compiler and simulator options under `targets.<name>.tools`. Only the
selected root target supplies tool settings. With `rtl sources --input NAME`,
the selected input is the RTL root.

```yaml
targets:
  sim:
    filesets: [rtl, testbench]
    tops: [soc_tb]
    tools:
      slang:
        single_unit: false
        tool_cwd: "."
        args: ["--timescale", "1ns/1ps"]
      xcelium:
        args: ["-access", "+rwc"]
        run_args: ["+seed=42"]
      verilator:
        args: ["--assert"]
        run_args: ["+seed=42"]
      vcs:
        args: ["-timescale=1ns/1ps"]
        run_args: ["+seed=42"]
```

- `single_unit` defaults to `true` independently for each built-in tool.
  All three simulators require `true`. In this example only Slang compiles files separately.
- `slang.tool_cwd` defaults to the invocation directory (`.`). Slang searches
  it before include directories. Use `null` for source-relative lookup.
- List arguments as strings. [Slang](cli.md#slang) uses `slang.args`.
  [Xcelium, VCS and Verilator](cli.md#simulation) read `args` for compilation and elaboration
  and `run_args` for the simulation step of `sim` and `gui`. Each simulator
  reads only its own entry under `tools`.
- `vectra rtl sources --format yaml` exports the declared `tools` mapping,
  including custom tool entries.

## Dependency targets

| Current target | Target requested from RTL dependencies |
| --- | --- |
| `sim` | `verif` |
| Any other name, including a custom target | Same name |

Every RTL dependency must declare the requested target, even if it has
only one target. Use an empty target such as `synth: {}` to forward a request
without contributing local files. When migrating from `targets.default`,
declare each name that consumers request or map it with `dependency_targets`.
The name `default` has no special meaning in `targets`. The `default` case
in a build context selector still works.

### Root overrides

Set `dependency_targets` by Conan package name. For example, this target
requests `trace-model` from the interrupt router, `verif` from the CPU
and `sim-trace` from any other direct RTL dependency.

```yaml
filesets:
  rtl: {add: [rtl]}
  testbench: {add: [tb]}
targets:
  sim-trace:
    filesets: [rtl, testbench]
    tops: [soc_tb]
    dependency_targets:
      demo.irq-router: trace-model
      demo.cpu: verif
```

The root can override direct or transitive RTL dependencies on every path.
Other recipes can select targets for direct dependencies only. Conflicting
requests fail unless the root explicitly chooses a target, in which case
Vectra warns and uses that choice. Overrides leave Conan versions and options unchanged.

## Source paths

Paths are relative to `sources.yaml`. Absolute paths and `${NAME}` also work.
A recipe's `source_variables_hook(self, root)` receives the manifest directory
and can override environment values for that recipe.

| Field | Selection rules |
| --- | --- |
| `add` | Files, globs or directories. Directories contribute `.sv` and `.v` recursively. List compiled headers explicitly or use a matching glob. |
| `exclude` | Filter selected `add` and `vlibs` paths, including explicit files. A directory match removes its descendants. Unmatched exclusions are allowed. |
| `incdirs` | Include search roots. For `"bus/defs.svh"`, list the parent of `bus`. See [`auto_incdirs`](#rtl-settings). |
| `vlibs` | Pass library files with `-v` and whole directories with `-y`. To filter individual files, select them with a glob. |

Git directory and glob searches respect `.gitignore`. An explicit file path
can include an ignored file. `rtl/*.sv` matches one level, `rtl/**/*.sv`
any depth. A glob in `add` must match.

### Generated RTL alongside Git sources

Keep handwritten RTL and `sources.yaml` in Git. For example, run a SystemRDL
generator into a Git-ignored `generated/` directory before local simulation
or publication. Declare that directory in `conanfile.py` so `vectra publish`
includes its contents in the Conan binary.

```python
from vectra.api import PackageRecipe


class Controller(PackageRecipe):
    name = "demo.controller"
    version = "1.0"
    pkg_types = ("rtl",)
    outputs = {"registers": {"directory": "generated"}}
```

Select the generated files in the same manifest as the handwritten RTL.

```yaml
filesets:
  rtl:
    add:
      - "${PACKAGE_ROOT}/generated/*.sv"
      - rtl/core.sv
    incdirs: ["${PACKAGE_ROOT}/generated/include"]
targets:
  synth: {filesets: [rtl]}
```

| Path | Local recipe or workspace | Installed dependency |
| --- | --- | --- |
| `rtl/core.sv` | Relative to `sources.yaml` | Relative to the checked-out `sources.yaml` |
| `${PACKAGE_ROOT}/generated/*.sv` | Under the recipe directory | Under that dependency's packaged artifacts |

Vectra reserves `${PACKAGE_ROOT}` as a prefix for `add`, `exclude`, `incdirs`
and `vlibs`. Neither the environment nor a recipe hook can override it.
Prefixed directories and globs include Git-ignored files. Keep output paths
the same locally and in the package so one manifest works in both places.
List generated include directories explicitly.

The prefix only selects files. [Outputs](recipes.md#outputsyaml) control what
gets published. Vectra does not run the generator.

### Leaf models

```yaml
filesets:
  memories:
    blackbox: true
    add: ["mem/*.sv"]
    vlibs: [rom.v, banks]
    modules: ["SRAM_*", fixed_ram]
targets:
  verif: {filesets: [memories]}
```

Use `blackbox: true` for self-contained or encrypted models. Simulators
receive the files. Package sorting skips their contents and [Slang](cli.md#slang)
omits their files, libraries and include directories. Optional `modules`
patterns document names only. Slang can still report unresolved references.

**Keep shared headers in a regular File Set.** A direct HDL include can
still cause the preprocessor to read an encrypted file.

## Conan options and build context

`select` applies one matching case per group, in order. This example uses
the package's Conan option `tracks` and the simulator's `eda_vendor`.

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
          default: {}
          cadence: {add: [models/cadence]}
          synopsys: {add: [models/synopsys]}
          verilator: {}
targets:
  verif: {filesets: [models]}
```

Declare each selector once per File Set. Quote numeric keys. Use `{}` for
a case that adds nothing. The `default` context case applies only when the
field is absent. A supplied value must match a case.

The simulators set `eda_vendor` to `cadence` (Xcelium), `synopsys` (VCS)
or `verilator` (Verilator), including for `--generate-only`. The selection applies to the
working recipe and all its RTL dependencies without changing Conan package IDs.
`vectra rtl sources` leaves the vendor unset and uses the `default` case above.
