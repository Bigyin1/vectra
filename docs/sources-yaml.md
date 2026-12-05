# RTL source lists

A repository can describe its HDL inputs in `sources.yaml` next to
`conanfile.py`. Vectra resolves component releases from `conan.lock` and
gathers the files declared by the project and its dependencies. The EDA tool
selects the design when it elaborates a top.

## Common inputs

A repository containing only HDL sources can use `sources: [.]`. The
`sources` field accepts files, directories, and glob patterns. Directory
entries collect `.v` and `.sv` files recursively. Use an explicit path or a
matching glob to compile a `.svh` header as an ordered input. When `sources`
is omitted, Vectra uses the recipe directory.

```yaml
sources:
  - rtl/compile_unit.svh
  - rtl/config.sv
  - 'rtl/**/*.sv'
exclude: [rtl/prototypes]
packages: [rtl/config_pkg.sv, 'rtl/pkg/*_pkg.sv']
incdirs: [include, 'vendor/*/include']
defines: [PROJECT_IP]
```

`sources`, `packages`, and `incdirs` combine explicit paths and glob patterns.
Vectra reads each list in order, expands each glob in sorted path order at
its position, and keeps the first occurrence of each resolved path. The
example puts the two explicitly listed RTL files before the glob's remaining
files. The same ordering applies to a target's `sources` and `include` lists.

Relative paths are interpreted from the manifest's directory. Absolute
paths and globs can point to shared models and include directories. Package
globs select files and include directory globs select directories. Vectra
places package files before the other HDL files, with dependency packages
before their consumers' packages.

Compiled memory and technology packages can provide a single-file model
as an artifact named under `rtl/`. For a model with its own source
configuration, put the manifest at `rtl/sources.yaml` so the RTL recipe
includes it when publishing.

## Targets

Targets are optional. A target works on the common sources, applies its file
additions and exclusions, and supplies compiler defines and zero or more
top names. A simulation target can suggest several testbench tops.

```yaml
sources: [rtl]
packages: [rtl/config_pkg.sv, rtl/types_pkg.sv]
incdirs: [include]
default_target: synth
targets:
  synth:
    defines: [SYNTHESIS]
    tops: [soc]
  sim:
    include: [tb, models/behavioral.sv]
    exclude: [rtl/physical_model.sv]
    defines: [SIMULATION]
    tops: [soc_tb, bus_tb]
  minimal:
    sources: [rtl/minimal]
    tops: [soc_min]
```

- A target's `sources`, when present, replaces the common ordinary source list.
- `include` adds files or directories. It can reintroduce an entry from the
  common `exclude` list.
- The target's `exclude` removes files or directories from the resulting
  ordinary source list. Use `include` and `exclude` together to substitute an
  implementation.
- The declared `packages` and `incdirs` apply across targets. Target `defines`
  join the common defines.
- Dependencies use their own default or published target. A target selected
  in a consumer controls that consumer's files.

Set `default_target` to select a target when the caller omits one. Without a
default, the common sources are available directly.

## Flow API

```python
from vectra.api.rtl import source_list

sources = source_list(catalog, recipe, target="sim")
hdl_arguments = [str(path) for path in sources.files]
```

Pass `sources.incdirs`, `sources.defines`, and the selected top to the tool.
`sources.tops` gives the target's suggested tops. The caller can supply a
top explicitly while using the same file list.

The stub RTL CLI accepts `--target` and `--module`. Its simulation command
uses each of the target's tops for a separate invocation, or uses the
explicit module selected by the caller.

Use the [JSON Schema](../schemas/sources.schema.json) in an editor that
supports YAML schemas.

## Physical lint

Use `exclude_macros=True` to assemble the RTL inputs for physical lint. The
source branches of hard macros and compiled memories stop at their primary
packages. Shared components reachable through another branch still supply
their files. `SourceList.macros` contains the exact references of the macro
dependencies in the resolved scope. Use `macro_artifacts()` to retrieve their
physical views.
