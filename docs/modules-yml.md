# The modules.yml format

`modules.yml` declares the HDL modules used to assemble a source list. The
component's Conan recipe declares the available packages and their versions,
while `deps.external` selects modules from those packages.

## File layout

Vectra discovers `modules.yml`, `modules.yaml`, `module.yml`, and `module.yaml`
throughout the component's source tree. Each file has a top-level `modules`
mapping. Module names are unique within the component, including across files.

Technology libraries and compiled memory packages that ship their RTL models
as artifacts include a manifest at `rtl/modules.yml`. The same module format
applies to those manifests.

## Example

The RTL recipe for this component declares `acme.stdlib/1.0` in
`requires_packages`. That package exports `reset_sync`.

```yaml
modules:
  counter_types:
    pkg_src: [rtl/counter_types.sv]

  counter:
    exported: true
    rtl_src: [rtl/counter.sv]
    incdirs: [include]
    defines:
      - COUNTER_WIDTH=8
      - def: COUNTER_TRACE
        when: SIM and TRACE
    deps:
      local: [counter_types]
      external:
        - name: acme.stdlib
          imports: [reset_sync]

  counter_tb:
    testbench: true
    rtl_src: [tb/counter_tb.sv]
    model_src:
      - path: 'tb/models/**/*.sv'
        when: SIM and not FPGA
    deps:
      local: [counter]
```

Selecting `counter_tb` with `SIM` and `TRACE` includes the counter RTL, its
dependencies, the simulation models, and the `COUNTER_TRACE` define. Adding
`FPGA` disables the model pattern in this example.

## Module fields

All fields in a module definition are optional. Boolean flags default to
`false`, and lists default to empty.

| Field | Purpose |
|---|---|
| `pkg_src` | HDL package files that must appear before RTL and model files |
| `rtl_src` | RTL source files |
| `model_src` | Behavioral or simulation model files |
| `incdirs` | Include directories passed to the tool |
| `defines` | Preprocessor definitions such as `COUNTER_WIDTH=8` |
| `deps.local` | Names of modules in the same component |
| `deps.external` | Imports from direct component dependencies |
| `exported` | Allows other components to import the module |
| `testbench` | Includes the module in testbench discovery |

### Paths and conditions

Entries in `pkg_src`, `rtl_src`, `model_src`, and `incdirs` are paths or glob
patterns. Provide a string for an unconditional entry or a mapping with
`path` and optional `when`. Relative paths start at the directory containing
the YAML file and stay inside the component source tree. Absolute paths can
point to shared storage, such as `/nfs/tech/1.0/sim/*.sv`.

Glob matches are sorted by path. A glob with no matches contributes no paths.
A missing literal file or include directory reports an error.

A define is a string or a mapping with `def` and optional `when`. A `when`
expression uses target names, parentheses, and the operators `and`, `or`,
and `not`. A target name evaluates to true when it is selected for that module.

## Dependencies and targets

List local module names in `deps.local`. Their target set comes from the
importing module. Each `deps.external` entry specifies `name` and a nonempty
`imports` list. Prefer the qualified component name, such as `acme.stdlib`.
A short name works when it identifies exactly one direct dependency. Each
external module must have `exported: true`.

Omit `targets` on an external import to use the imported component's defaults.
For configurable soft IP, `targets: [SIM]` selects a specific set and
`targets: []` selects the empty set. Published hard macros and compiled
memories use the top module and target set fixed by their package.

An individual source list can select each module with only one target set.
If two import paths request different sets for the same module, Vectra reports
a conflict. A cycle in the selected module graph also reports an error.

## Source lists and testbenches

Vectra starts at the top selected by the flow command or package metadata and
visits the modules reachable from it. Within each source group, dependencies
come before the modules that import them. `SourceList.files` combines
`pkg_src`, `rtl_src`, and `model_src` in that order. Duplicate paths retain
their first occurrence.

Mark a testbench with `testbench: true` and declare the design it exercises
as a module dependency. A flow can request a source list for one testbench or
a separate list for every marked testbench. For physical lint, the flow can
select the hard macro's physical views and retain sources reachable through
other dependency paths. [Flow design](flow-design.md#tool-inputs-from-the-same-component-graph)

## Editor support

Associate the supplied [JSON Schema](../schemas/modules.schema.json) with
your module files. With YAML Language Server, add this comment at the top
of the file and adjust the path relative to the YAML file.

```yaml
# yaml-language-server: $schema=./modules.schema.json
```

[Schema association in YAML Language Server](https://github.com/redhat-developer/yaml-language-server/blob/main/README.md#using-a-modeline)
