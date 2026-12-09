# RTL source lists

A repository can describe its HDL inputs in `sources.yaml` next to
`conanfile.py`. Vectra resolves component releases from `conan.lock` and
gathers the files declared by the project and its dependencies. The EDA tool
selects the design when it elaborates a top.

Use unique YAML keys within each mapping. Vectra reports the repeated key
and its location in the manifest.

## Common inputs

A repository containing only HDL sources can use `sources: [.]`. The
`sources` field accepts a list or a mapping with `prepend`, `add`, and
`exclude`. A mapping starts with an empty list. Vectra gathers `prepend`
entries before `add` entries and then applies `exclude`. When `sources` is
omitted, Vectra uses the recipe directory.

Source entries can be files, directories, or glob patterns. Directory entries
such as `rtl` and `.` collect `.v` and `.sv` files recursively. Use an explicit
path or a matching glob to compile a `.svh` or `.vh` header as an ordered input.

```yaml
sources:
  add:
    - rtl/compile_unit.svh
    - rtl/config.sv
    - 'rtl/**/*.sv'
  exclude: [rtl/prototypes]
incdirs: [include, 'vendor/*/include']
defines: [PROJECT_IP]
```

`sources` and `incdirs` combine explicit paths and glob patterns.
Vectra reads each list in order, expands each glob in sorted path order at
its position, and keeps the first occurrence of each resolved path. The
example lists two non-package files before the glob's remaining non-package
files. The same ordering applies to path lists inside targets.

All relative paths, including those in targets and globs, start in the
directory containing `sources.yaml`. Absolute paths and globs can point to
shared models and include directories. Include directory globs select directories.

## Top modules

Declare tool entry points in each target's `tops` list. A hard macro names
its `release_target` in the working source manifest. A compiled memory names
it in the packaged `rtl/sources.yaml`. Each of these release targets must
declare exactly one top. Vectra records that name as `rtl.top` in the published
package metadata for downstream stages.

```yaml
sources:
  add: [.]
  exclude: [soc_tb.sv, soc_trace_tb.sv]
release_target: synth
sim_target: sim
targets:
  synth:
    tops: [soc]
  sim:
    sources:
      add: [soc_tb.sv, soc_trace_tb.sv]
    tops: [soc_tb, soc_trace_tb]
```

Soft IP and technology libraries can omit `tops`. In this example,
`lint` and `sources` use `soc`, and `simulate` adds the excluded testbench
files and runs `soc_tb` and `soc_trace_tb` separately. Vectra checks the
selected target's declared `tops` against that component's selected files.
It also checks literal includes, explicit `vlibs` files and `<top>.v` or
`<top>.sv` in `vlibs` directories. This check looks for literal declarations.
The EDA tool evaluates macros and elaborates the design.

## Include directories

When `incdirs` is omitted, Vectra adds each directory containing a
`.svh` or `.vh` file to the include search path. It looks recursively
inside directories selected by `sources` and beside files selected directly
or by a glob. Source targets and exclusions also apply to header discovery.

For example, `sources: [rtl, include]` finds headers in both trees and
compiles the `.sv` and `.v` files. An include directory can contain only
headers.

Set `incdirs` explicitly to choose the exact search path and its order.
An empty list disables discovery. Target `incdirs` edits can prepend,
append, or exclude paths from the common search path, including discovered
directories.

## Single compilation unit

Set `single_unit: true` in the root project's `sources.yaml` to place
each component's selected `.svh` and `.vh` files without package declarations
before its SystemVerilog packages and other HDL inputs. This applies to the
project and all its RTL dependencies. Select headers for compilation through
explicit file paths or matching globs in the component's `sources`. The relative
order of non-package headers follows that list. Directory entries contribute
headers to include directory discovery.

```yaml
single_unit: true
sources:
  - rtl/include/config.vh
  - rtl/include/types.svh
  - rtl
```

Source targets and exclusions apply to header selection. An explicit `incdirs`
list sets the include search path independently. Use `SourceList.single_unit`
to configure the EDA tool's compilation mode.

## SystemVerilog package order

Vectra discovers SystemVerilog `package` declarations in the files selected
by `sources` after applying the target and exclusions. Each Conan dependency's
complete source block precedes those of its consumers. Within a block, Vectra
places package declarations before ordinary HDL sources. Literal references
such as `import types_pkg::*` and `types_pkg::word_t` put each provider before
its users. The order in `sources` breaks ties.
An explicitly selected `.svh` that declares a package follows this order in both
compilation modes. Headers reached only through the include search path are
handled by the EDA tool when it processes the include directive.

The scan ignores comments, strings, and macro definitions. It reads the
selected files directly, including declarations inside conditional branches.
The EDA tool handles preprocessing and includes. Use targets to select
different files when configurations declare alternative packages. Vectra
reports duplicates and cycles within the same component.

## Verilog libraries

Use `vlibs` for library search directories and library files. Vectra returns
these paths in `SourceList.vlibs` in dependency and declaration order.
It leaves the contents of library directories for the EDA tool to look up.
Put the files you want to compile eagerly in `sources`. Keep library
directories outside the directory trees selected by `sources` to avoid
including their files eagerly.

Pass the paths to the tool with its Verilog library options. Icarus Verilog
uses `-y` for search directories and `-l` for library files.
[Icarus Verilog command-line flags](https://steveicarus.github.io/iverilog/usage/command_line_flags.html)

A thin package can carry just `rtl/sources.yaml`. Declare a versioned
`RtlRecipe` with `track_sources = False` and add it to the consumer's Conan
requirements. For example, a DesignWare package can declare the following.

```yaml
sources: []
vlibs:
  - '${DC_HOME}/dw/sim_ver'
```

Vectra expands `${NAME}` in source paths, exclusions, include directories, and
library paths when it generates a source list. Each worker uses the variables
in its own process environment. Load your site's EDA module or export the
required variables before invoking the flow. A missing or empty variable in
an applied path fails with the variable name and manifest path. Conan
publication stores the manifest with the variable references, so the same
package release can use different installation paths on different workers.

An RTL recipe can compute the bindings in `source_variables_hook(root)`.
Vectra calls the hook before expanding paths in that component's manifest.
It receives the directory containing the manifest and returns a dictionary of
strings. The bindings override the corresponding environment values for that
component.
For example, the recipe can load a site-specific Genus module in a child
process and return the installation path.

```python
from pathlib import Path
from subprocess import check_output

from vectra.api.recipes import RtlRecipe


class Recipe(RtlRecipe):
    name = "eda.genus_models"
    version = "1.0"
    track_sources = False

    def source_variables_hook(self, _root: Path) -> dict[str, str]:
        command = 'module load "$1" >&2 && printf "%s" "$GENUS_HOME"'
        home = check_output(
            ["bash", "-lc", command, "vectra", "genus/site-version"], text=True
        ).strip()
        return {"GENUS_HOME": home}
```

With this recipe, `rtl/sources.yaml` can use `${GENUS_HOME}` directly.
Set `genus/site-version` to the module name at your site.

## Technology library models

A technology library can set `track_sources = True` to resolve its RTL from
the published Git commit. Put `sources.yaml` next to `conanfile.py` and declare
the RTL model paths there. Liberty, LEF, and GDS can still be shipped in the
Conan package or referenced on shared storage.

With `track_sources = False`, use `rtl/sources.yaml` in the package to describe
packaged or external RTL models.

An absolute path is used on the machine generating the source list. For a
technology library whose models are on NFS, put the following in
`rtl/sources.yaml` next to the recipe's other RTL inputs.

```yaml
sources:
  - /nfs/pdk/rev42/verilog/stdcells.v
  - '/nfs/pdk/rev42/verilog/io/*.sv'
  - /nfs/pdk/rev42/verilog/cell_types.sv
incdirs:
  - /nfs/pdk/rev42/verilog/include
```

The Conan package ships the declared manifest, including when
`publish(files=…)` supplies the model artifacts. The source list points to
the models on NFS, so mount the same path on each machine that generates a
source list.
Use release-specific directories to keep each published version tied to its
models. Relative paths in the same manifest still point to files next to it.
A technology package can also supply a single packaged model under `rtl/`
and use the default source discovery.

## Targets

Each target can change `sources`, `incdirs`, and `vlibs` independently, add
compiler defines, and declare one or more tops. A simulation target can name
several testbench tops.

```yaml
sources: [rtl]
incdirs: [include]
release_target: synth
sim_target: sim
targets:
  synth:
    defines: [SYNTHESIS]
    tops: [soc]
  sim:
    sources:
      prepend: [rtl/sim_defines.svh]
      add: [tb, models/behavioral.sv]
      exclude: [rtl/physical_model.sv]
    incdirs:
      prepend: [tb/include]
      exclude: [include]
    defines: [SIMULATION]
    tops: [soc_tb, bus_tb]
  minimal:
    sources: [rtl/minimal, rtl/config_pkg.sv]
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

`release_target` selects the inputs for the RTL release, lint, and ordinary
source lists. Hard macros and compiled memories must name a release target.
Other components use the common sources when there is no release target.

`sim_target` selects the root project's default target for `simulate`.
When it is omitted, choose a target with `--target`, or pass a positional top
to simulate with the common inputs. Local `sources`, `lint`, and `simulate`
accept any declared `--target`, including in a hard macro or compiled memory
checkout. Each dependency uses its own release inputs, including when the
consumer runs a simulation.

Vectra records both target names in the RTL package metadata when they are
set. The `rtl` field in the package payload is reserved for metadata derived
from the manifest.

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

Pass `sources.incdirs`, `sources.defines`, `sources.vlibs`, and the selected top to the tool.
Use `sources.single_unit` when selecting the tool's compilation mode.
`sources.tops` gives the selected target's declared tops. The caller can supply a
top explicitly while using the same file list.

The stub RTL CLI accepts `--target` and a positional top. Its simulation
command runs once for each of the target's tops, or for the explicit top
selected by the caller.

Use `sources` to inspect the effective inputs for a target without running a tool.

```sh
vectra-stub-rtl sources --target sim
vectra-stub-rtl sources soc_tb --target sim
vectra-stub-rtl sources --recipe rtl/conanfile.py --target sim --output sim-sources.yaml
```

Select a recipe with `--recipe`. The default is `./conanfile.py`. Write the report
to a file with `--output` or `-o`. The YAML
report includes the tops, compilation mode, defines, include directories,
Verilog libraries, and full file paths. Comments in `files` mark SystemVerilog package files,
headers, and the other Verilog and SystemVerilog sources. A file type can
appear in several blocks to preserve compilation order.

Register this command in a flow's Typer application with
`vectra.tools.cli.add_sources_command(app)`.

Enable shell completion with `vectra-stub-rtl --install-completion`.
The RTL commands offer declared `--target` values and top names for
the selected target. By default, `sources` and `lint` use the release
selection and `simulate` uses the simulation selection. Completion reads the
local manifest when exactly one standard manifest is present next to the recipe
or under its `rtl/` directory. Flow commands can use `RtlTarget` for `--target` and
choose `RtlTopArgument` or `RtlTestbenchArgument` for a positional top.
For a `--top` option, use `RtlTop` or `RtlTestbench`. All annotations are
available from `vectra.tools.cli`. Name the recipe parameter `recipe` or
`path`, and the target parameter `target`.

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
