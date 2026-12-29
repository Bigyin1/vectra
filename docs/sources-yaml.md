# Source lists with `sources.yaml`

`sources.yaml` groups files into File Sets. Each target picks the sets to
include, in order. See the [SoC example](../examples/projects/soc/rtl/sources.yaml)
and [editor schema](../schemas/sources.schema.json).

This file is optional. A package can publish a different description of
its inputs as an artifact in [`outputs.yaml`](recipes.md#outputsyaml).
A consuming script can locate that artifact through `inputs.yaml` and
interpret it independently. Only `sources.yaml` enables Vectra's built-in
source list traversal.

## Targets and File Sets

A list under `filesets` contains paths. A list under `targets` names File Sets
in compilation order.

```yaml
filesets:
  rtl: [rtl]
  testbench: [tb]

targets:
  synth: [rtl]
  sim: [rtl, testbench]
```

Expand a File Set with `files` to add search paths or exclusions. Expand a
target with `filesets` to add tops, defines or tool settings. Both forms
can appear in the same manifest.

```yaml
filesets:
  rtl:
    files: [rtl]
    exclude: [rtl/unused]
    incdirs: [include]
  testbench: [tb]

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

### Reuse a target

Use a YAML anchor and `<<` to inherit a target. A list replaces the inherited
list. Use `filesets_append`, `defines_append` or `tops_append` to extend it
instead. Each target is expanded before the next one inherits it. Nested
mappings such as `tools` are replaced as a whole.

```yaml
filesets:
  rtl: [rtl]
  assertions: [sva]
  tb: [tb]

targets:
  export: &design
    filesets: [rtl]
  lint: &checked
    <<: *design
    filesets_append: [assertions]
  sim:
    <<: *checked
    filesets_append: [tb]
    defines_append: [SIMULATION]
    tops: [soc_tb]
```

Here `sim` compiles `rtl`, then `assertions`, then `tb`. Consumers of the
package get just `rtl` by default.

## RTL settings

`sort_packages` defaults to `true`. Within each File Set, Vectra puts
SystemVerilog packages first and orders them by explicit `import` statements.
Other files keep their relative order. A cycle or duplicate package across
files triggers a warning and preserves the original File Set order.
Set `sort_packages: false` for manual ordering.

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
        slang_options: ["--timescale", "1ns/1ps"]
      xcelium:
        xrun_options: ["-access", "+rwc"]
        run_options: ["+seed=42"]
      verilator:
        verilator_options: ["--assert"]
        run_options: ["+seed=42"]
      vcs:
        vcs_options: ["-timescale=1ns/1ps"]
        run_options: ["+seed=42"]
```

- `single_unit` defaults to `true` independently for each built-in tool.
  All three simulators require `true`. In this example only Slang compiles files separately.
- `slang.tool_cwd` defaults to the invocation directory (`.`). Slang searches
  it before include directories. Use `null` for source-relative lookup.
- Write each argument as a string. The selected simulator reads its own
  build options and uses `run_options` for the simulation step of `sim` or `gui`.
  For Xcelium, Vectra passes these arguments to `xrun -R`.
- The [simulator CLI](cli.md#simulator-options) and [Slang](cli.md#slang)
  accept the same option names. CLI values follow the target's arguments
  in order, including repeated values.
- `vectra rtl sources --format yaml` exports the declared `tools` mapping,
  including custom tool entries.

## Dependency targets

Conan resolves packages and versions. Vectra looks for `sources.yaml` in
each dependency, regardless of `pkg_types`. A package without that file
ends the branch for this traversal. Other paths to a shared dependency
remain available. Select a dependency directly with `--input NAME` to start
there. A malformed file raises an error.

Vectra uses each participating dependency's
`export` target, including transitive dependencies. Declare it explicitly
even for a package with a single target. An empty `export: {}` contributes
only its dependencies. The root can use any declared target.

The root target name is available as `flags.target` throughout the graph.
Use it to add files or defines to a dependency's export. For example, a CPU
can supply simulation models without exposing its own testbench.

```yaml
filesets:
  core: [rtl]
  models: [models]
  tb: [tb]
targets:
  export:
    filesets: [core]
    select:
      flags.target:
        sim: {filesets: [models], defines: [CPU_SIM]}
        default: {}
  behavioral: [models]
  sim:
    filesets: [core, models, tb]
    tops: [cpu_tb]
```

### Global flags

The selected root target sets defaults for the entire RTL graph. A dependency
always uses `export`. Its own `flags` apply only when it becomes the root,
for example with `vectra rtl sources --input NAME`. Each package decides which
flags to use. Flags leave Conan options, package IDs and dependencies unchanged.

Vectra sets `flags.target` to the root target name. The launcher supplies
the other built-in flags, including during `--setup-only`. With
`vectra run --tool NAME` these flags come from the selected simulator.

| Command | `flags.tool` | `flags.eda_vendor` |
| --- | --- | --- |
| `vectra xcelium` | `xcelium` | `cadence` |
| `vectra vcs` | `vcs` | `synopsys` |
| `vectra verilator` | `verilator` | `verilator` |
| `vectra slang` | `slang` | Unset |
| `vectra rtl sources` | Unset | Unset |

Use `target`, `tool` and `eda_vendor` only in selectors. These names are
reserved in target `flags` and on the command line.

A root project can request behavioral SRAM models for simulation.

```yaml
filesets: {rtl: [soc.sv], tb: [soc_tb.sv]}
targets:
  sim:
    filesets: [rtl, tb]
    tops: [soc_tb]
    flags: {memory_model: behavioral, trace: false}
```

The SRAM package chooses files in its export. This also works when the SRAM
is a transitive dependency shared by several consumers.

```yaml
filesets:
  models:
    select:
      flags.memory_model:
        behavioral: [behavioral.sv]
        physical: [physical.sv]
        default: [behavioral.sv]
targets:
  export:
    filesets: [models]
    select:
      flags.trace:
        "true": {defines: [SRAM_TRACE]}
        default: {}
```

Override the root defaults for one invocation.

```sh
vectra rtl sources -t sim --flag memory_model=physical
vectra slang -t sim --flag trace
vectra xcelium sim --flag memory_model=physical --flag trace
```

Flag names start with a letter or underscore and can also contain digits
and hyphens. Values can be strings, integers or booleans. Quote boolean and
numeric case labels. A bare `--flag trace` means `--flag trace=true`.
Use `--flag trace=false` to disable it. The last value wins.
For `flags.*`, `default` matches missing and unlisted values. Without a
matching case or fallback, selection fails.

## Simulation hooks

Use `scripts` to name commands in the root manifest. List the names in
execution order under the selected target. Each top runs its own hooks
inside its [simulation directory](cli.md#where-simulation-files-go).

```yaml
filesets: {tb: [tb.sv]}
scripts:
  prepare:
    cmd: [python3, "${ROOT}/scripts/prepare.py", input.hex]
    env: {PROFILE: smoke}
  check:
    cmd: [python3, "${ROOT}/scripts/check.py", results.log]
targets:
  sim:
    filesets: [tb]
    tops: [tb]
    hooks:
      pre_run: [prepare]
      post_run: [check]
```

`cmd` is an argument list. `${ROOT}` expands to the directory containing
the root `sources.yaml` in arguments and `env` values. Environment overrides
apply only to that invocation. Keep secrets out of the manifest. The generated
Makefile and `edam.json` contain the commands and their environment settings.

Only the root project supplies executable hooks. Dependencies contribute RTL
without running their scripts. The first failure stops the sequence.
Post hooks run only on success. A failing `post_build` prevents build reuse.
The file list is already resolved before `pre_build`. Publish generated sources
as [package artifacts](#generated-rtl-alongside-git-sources).

## Source paths

Paths are relative to `sources.yaml`. Absolute paths and `${NAME}` also work.
A recipe's `source_variables_hook(self, root)` receives the manifest directory
and can override environment values for that recipe.

| Field | Selection rules |
| --- | --- |
| `files` | Files, globs or directories. Directories contribute `.sv` and `.v` recursively. List compiled headers explicitly or use a matching glob. |
| `exclude` | Filter selected `files` and `vlibs` paths, including explicit files. A directory match removes its descendants. Unmatched exclusions are allowed. |
| `incdirs` | Include search roots. For `"bus/defs.svh"`, list the parent of `bus`. Use this for external directories without enumerating their files. |
| `vlibs` | Pass library files with `-v` and whole directories with `-y`. To filter individual files, select them with a glob. |

Git directory and glob searches respect `.gitignore`. An explicit file path
can include an ignored file. `rtl/*.sv` matches one level, `rtl/**/*.sv`
any depth. A glob in `files` must match.

### File types and headers

A path can carry attributes. Set defaults on the File Set and override
them per file or glob. The short list form also accepts annotated entries.

```yaml
filesets:
  headers:
    is_include_file: true
    files:
      - "include/**/*.svh": {include_path: include}
      - "vendor/*.vh"
  rtl:
    file_type: systemVerilogSource
    files:
      - types.svh
      - controller.sv
      - legacy.v: {file_type: verilogSource}
      - local/config.svh: {is_include_file: true}
targets:
  export: [headers, rtl]
```

- `is_include_file: true` contributes the parent directory of each matched
  header to the include search path. The header stays out of compilation
  and package sorting. A directory entry in this mode finds `.svh`, `.vh`
  and `.h` recursively. An ordinary explicit `types.svh` still compiles.
- `include_path` sets a search root relative to the manifest. Here
  `include/bus/axi.svh` can be included as `"bus/axi.svh"`. Explicit
  `incdirs` precede derived roots within each File Set. Use `incdirs` alone
  for large NFS trees to avoid scanning them.
- EDAM uses the file's `file_type`, then the File Set default, then the
  extension. Vectra infers `systemVerilogSource` for `.sv` and `.svh`, and
  `verilogSource` for `.v` and `.vh`. For other formats set the type explicitly.

### Scripts and other file types

A `file_type` can be any nonempty string without whitespace. Vectra
preserves the value in EDAM and in the YAML export's `file_types` map.
Each tool decides which types it understands.

```yaml
filesets:
  design: [rtl]
  setup: {file_type: tclSource, files: ["scripts/*.tcl"]}
targets:
  sim: [design, setup]
```

Use `vectra rtl sources -t sim --file-type tclSource` to list only the scripts.
A native `.f` file carries paths without type information. Listing a script
does not run it. A backend can use it, for example as Xcelium's `-input`.

Directory scans select `.sv` and `.v` by default. A directory with an
explicit type other than `verilogSource` or `systemVerilogSource` contributes
all its files with that type. Prefer a glob for a directory with mixed content.
Only Verilog and SystemVerilog files participate in package ordering and Slang
checks. Other files retain their positions.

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
    track_sources = True
    outputs = {"registers": {"directory": "generated"}}
```

Select the generated files in the same manifest as the handwritten RTL.

```yaml
filesets:
  rtl:
    files:
      - "${PACKAGE_ROOT}/generated/*.sv"
      - rtl/core.sv
    incdirs: ["${PACKAGE_ROOT}/generated/include"]
targets:
  export: [rtl]
```

| Path | Local recipe or workspace | Installed dependency |
| --- | --- | --- |
| `rtl/core.sv` | Relative to `sources.yaml` | Relative to the checked-out `sources.yaml` |
| `${PACKAGE_ROOT}/generated/*.sv` | Under the recipe directory | Under that dependency's packaged artifacts |

Vectra reserves `${PACKAGE_ROOT}` as a prefix for `files`, `exclude`, `incdirs`
`include_path` and `vlibs`. Neither the environment nor a recipe hook can override it.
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
    files: ["mem/*.sv"]
    vlibs: [rom.v, banks]
targets:
  export: [memories]
```

Use `blackbox: true` for self-contained or encrypted models. Simulators
receive the files. Package sorting skips their contents and [Slang](cli.md#slang)
omits their files, libraries and include directories. Slang can still
report unresolved references.

**Keep shared headers in a regular File Set.** A direct HDL include can
still cause the preprocessor to read an encrypted file.

## Conan options and global flags

`select` applies one matching case per group, in order. This example uses
the package's Conan option `tracks` and the simulator's `eda_vendor`.

```yaml
filesets:
  models:
    files: [models/common]
    select:
      options.tracks:
        "3": [models/3t]
        "4": [models/4t]
      flags.eda_vendor:
        default: []
        cadence: [models/cadence]
        synopsys:
          files: [models/synopsys]
          incdirs: [models/synopsys/include]
        verilator: []
targets:
  export: [models]
```

Start with the File Set's own paths, then apply one case per selector in
declaration order. Each case can be a list of files or a mapping with
`files`, `exclude`, `incdirs` and `vlibs`. Use `[]` to contribute nothing.
Exclusions apply to the combined selection within the File Set.

Declare each selector once. Quote numeric keys. Each `options.<name>` selector
requires a matching Conan option and case. A `flags.<name>` selector can
supply a `default` case for missing or unlisted values, including when
`vectra rtl sources` runs without a tool or vendor.

Target-level `select` uses the same selectors. Each matching case appends
`filesets` and `defines` to the target in selector order. Use `{}` to add
nothing. File Set selectors still choose paths within that set.
