# RTL source lists

A repository can describe its HDL inputs in `sources.yaml` next to
`conanfile.py`. Vectra resolves component releases from `conan.lock` and
gathers the files declared by the project and its dependencies. The EDA tool
selects the design when it elaborates a top.

## Common inputs

A repository containing only HDL sources can use `sources: [.]`. The
`sources` field accepts files, directories, and glob patterns. Directory
entries such as `rtl` and `.` collect `.v` and `.sv` files recursively. Use an explicit path or a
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
files. The same ordering applies to path lists inside targets.

All relative paths, including those in targets and globs, start in the
directory containing `sources.yaml`. Absolute paths and globs can point to
shared models and include directories. Package
globs select files and include directory globs select directories.

## SystemVerilog package order

List SystemVerilog package files in the `packages` field. Vectra places them before
the remaining HDL files. Within each Conan component, Vectra uses package
declarations and literal references such as `import types_pkg::*` and `types_pkg::word_t` to put each
provider before its users. When several files are ready, the order in `packages`
breaks the tie. Conan dependency order determines the order of the component
groups.

This scan reads the selected package files directly. The EDA tool handles
preprocessing, including conditional branches, includes, and references it
supplies itself. Use targets to select different package files when configurations
declare alternative packages. Vectra reports duplicate declarations in
different files of the same group and cycles between its files.

## Models on shared storage

An absolute path is used on the machine generating the source list. For a
technology library whose models are on NFS, put the following in
`rtl/sources.yaml` next to the recipe's other RTL inputs.

```yaml
sources:
  - /nfs/pdk/rev42/verilog/stdcells.v
  - '/nfs/pdk/rev42/verilog/io/*.sv'
packages:
  - /nfs/pdk/rev42/verilog/cell_types.sv
incdirs:
  - /nfs/pdk/rev42/verilog/include
```

The Conan package ships the manifest. The source list points to the models
on NFS, so mount the same path on each machine that generates a source list.
Use release-specific directories to keep each published version tied to its
models. Relative paths in the same manifest still point to files next to it.
A compiled memory or technology package can also supply a single packaged
model under `rtl/` and use the default source discovery.

## Targets

Targets are optional. Each target can change `sources`, `packages`, and
`incdirs` independently, add compiler defines, and suggest one or more tops.
A simulation target can name several testbench tops.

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
    sources:
      prepend: [rtl/sim_defines.svh]
      add: [tb, models/behavioral.sv]
      exclude: [rtl/physical_model.sv]
    packages:
      add: ['tb/pkg/*_pkg.sv']
    incdirs:
      prepend: [tb/include]
      exclude: [include]
    defines: [SIMULATION]
    tops: [soc_tb, bus_tb]
  minimal:
    sources: [rtl/minimal]
    packages: [rtl/config_pkg.sv]
    incdirs: []
    tops: [soc_min]
```

- A list replaces that field's common entries. An empty list clears them.
- Use `prepend` to add paths at the beginning and `add` to append paths.
  The first occurrence of each path determines its position.
- `exclude` applies after both additions. It accepts paths and globs.
  For `sources`, additions can reintroduce a path excluded by the common
  declaration. A path selected in two fields is excluded from each field
  individually.
- Target `defines` join the common defines.

- Dependencies use their own default or published target. A target selected
  in a consumer controls that consumer's files.

Set `default_target` to select a target when the caller omits one. Without a
default, the common sources are available directly.

Defines apply to the entire tool invocation. Vectra keeps the first occurrence
of each distinct definition. When several components or target settings give
one name different definitions (for example, `WIDTH=8` and `WIDTH=32`), Vectra
logs a warning identifying the first component that supplied each definition.
The tool receives both arguments in their original order.

Set compilation mode defines such
as `SIM` in the root project's target. A released hard macro's behavioral model
must preserve its behavior under the parent's mode defines. Use SystemVerilog
parameters for instance settings in soft IP. For example, two FIFO instances
can use different widths with the same source list and package version.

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
dependencies in the resolved scope. The flow chooses the coordinates of the
physical package and calls `Catalog.get_result(primary_ref, result_ref)`.
Backend stages that already have a netlist can use
`RtlPackage.physical_dependencies()` to resolve macro references and retrieve
the direct technology libraries without checking out RTL sources.
