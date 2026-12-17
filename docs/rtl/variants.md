# Conditional inputs and models

[RTL quickstart](README.md) · [`sources.yaml` reference](sources-yaml.md)

Use a target to select File Sets for a particular operation. Use `select`
inside a File Set to adapt its contents to a component configuration or
the tool that will consume the files.

| Setting | Scope | Example |
| --- | --- | --- |
| `conan_option` | Component package ID | CPU variant or technology track count |
| `context` | Current tool invocation | EDA vendor or simulation mode |
| `blackbox` or `encrypted` | File Set | Models to pass through to the tool without parsing their bodies in PySlang |

## Conan options and build context

For example, set `tracks` in a technology library's Conan recipe
to keep the track count consistent across the dependency graph.

```python
options = {"tracks": ["3", "4"]}
default_options = {"tracks": "4"}
```

In `sources.yaml`, select the models for that configuration, then add
the files for the tool and simulation mode.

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
group. YAML anchors let multiple File Sets reuse the same selector list.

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
`vectra-stub-rtl --eda-vendor cadence slang -t verif` to check the design and record the
selected inputs and the context the flow supplied. See the
[CLI reference](../advanced/cli.md) to add options to a flow.

## Model libraries

### Leaf models

Use `blackbox: true` for self-contained models such as a large collection of
SRAMs. The EDA tool still gets every selected file and library. PySlang skips
the model bodies during ordering and validation.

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
by PySlang. It never infers names from paths. Use specific patterns, since
a broad pattern can hide typos anywhere in the design. Leaving `modules`
empty keeps unknown-module errors visible. A File Set contributes its names
only if at least one source or library remains after selection and exclusions.

A dependency may supply its own declared top through a matching `modules`
entry. The root top still needs readable RTL. PySlang cannot check ports,
parameters or internals of skipped modules. Keep their files out of textual
includes and ordinary library search paths.

Use separate File Sets and select them by target to choose which models
to pass to the tool. A File Set can be either a black box or encrypted.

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
