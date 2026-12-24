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
  Xcelium requests `sim` unless you pass another target.
- Use `-t sim` in this example to include the testbench. Add
  [`--dev`](cli.md#development-dependencies) for verification packages.
- **List tops explicitly.** Simulation and Slang need a top. A positional
  top overrides `tops` for one run. File list export works without one.
- Each target is complete. A target with no `filesets` adds no local files.
  Use separate File Sets to [control compilation order](single-unit.md).

## RTL settings

All RTL settings are optional. To override a default, add the key alongside
`filesets` and `targets` in `sources.yaml`. Vectra uses these defaults when
the keys are omitted.

```yaml
single_unit: true
sort_packages: true
auto_incdirs: false
tool_cwd: "."
slang:
  args: []
```

- `single_unit` selects shared compilation. Xcelium requires `true`.
- `sort_packages` controls [package ordering](single-unit.md) for all File Sets.
- `auto_incdirs` enables header directory discovery. Each dependency inherits
  the root setting unless its own manifest explicitly enables or disables it.
- `tool_cwd` is the first directory searched for includes by Slang. Relative
  paths use the invocation directory. Set `null` for source-relative lookup.
- `slang.args` supplies additional arguments to [`vectra slang`](cli.md#slang).

The selected RTL root controls all settings except local header discovery.
With `vectra rtl sources --input NAME`, the selected input is the RTL root.
Packaged models use `rtl/sources.yaml`. Keep logging options on the
[command line](cli.md).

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
| `incdirs` | Include search roots. For `"bus/defs.svh"`, list the parent of `bus`. See [automatic discovery](single-unit.md#include-search). |
| `vlibs` | Pass library files with `-v` and whole directories with `-y`. To filter individual files, select them with a glob. |

Git directory and glob searches respect `.gitignore`. An explicit file path
can include an ignored file. `rtl/*.sv` matches one level, `rtl/**/*.sv`
any depth. A glob in `add` must match.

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
targets:
  verif: {filesets: [models]}
```

Declare each selector once per File Set. Quote numeric keys. Use `{}` for
a case that adds nothing. The `default` context case applies only when the
field is absent. A supplied value must match a case.

Xcelium supplies `cadence`. Context applies
across the graph without changing Conan package IDs.
