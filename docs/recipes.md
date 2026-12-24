# Recipes and project files

Give each package its own directory, `conanfile.py` and `conan.lock`.
Related packages can share a repository and have independent versions.
Use any valid Conan name. Dots in a package name have no special meaning.

## Package types

Declare one or more types on each `PackageRecipe`. Types are distinct,
nonempty strings without surrounding spaces. Each type names one group
in [`inputs.yaml`](#dependency-installation). Dots are optional and have no
special meaning.

```python
from vectra.api import PackageRecipe


class Layout(PackageRecipe):
    name = "cpu-layout"
    version = "2.0"
    types = ("pnr", "physical")
    outputs = "output.yaml"
```

This package appears in both `inputs.pnr` and `inputs.physical`.
`RtlRecipe` adds `rtl` automatically. Declare additional types such as
`soft-ip`, `hard-macro`, `compiled-memory` or `techlib` as needed.

When migrating, replace `component_kind` and any groups inferred from names
with explicit types. Republish packages that lack `vectra.types` in
`conandata.yml` and refresh consumer lockfiles. Scripts should read
`name` instead of `namespace`, `component`, `team` and `type`.

## Dependency scopes

| Scope | Recipe declaration | Who needs it |
| --- | --- | --- |
| `runtime` | `requires = "demo.cpu/1.0"` | This package and its consumers |
| `build` | `self.build_input("demo.cpu/1.0")` in `requirements()` | Only the stage preparing the result |
| `dev` | `test_requires = "demo.vip/1.0"` | Local simulation and [`--dev` runs](cli.md#development-dependencies) |
| `tool` | `tool_requires = "generator/1.0"` | Conan's build environment, outside file lists and `inputs.yaml` |

**Choose the scope for each use.** The same CPU layout is optional for
[SoC RTL checks](../examples/projects/soc/rtl/conanfile.py) and required for
[synthesis](../examples/projects/soc/backend/synth/conanfile.py).

`PackageRecipe` and `RtlRecipe` provide `self.build_input(ref)` as shorthand
for the private host requirement `self.requires(ref, visible=False)`. Use the full call
for extra arguments such as `options`. Conan may still fetch private recipes
when installing a published result, but normally skips their archives and
Git checkouts.

## RTL checkout

```python
from vectra.api import RtlRecipe


class Controller(RtlRecipe):
    name = "demo.controller.rtl"
    version = "1.1"
    types = ("hard-macro",)
    requires = ("demo.stdlib/1.0", "demo.cpu/1.0")
```

- `RtlRecipe` tracks Git sources by default. Publish from a
  clean checkout with the commit available at the configured origin.
- `vectra rtl sources --exclude-macros` skips `hard-macro` and `compiled-memory`
  branches after installation. Shared inputs reached elsewhere remain.
- Set `track_sources = False` to package models and `rtl/sources.yaml`
  alongside physical files. See [memory](../examples/projects/sram-256x32)
  and [technology library](../examples/projects/techlib) recipes.

For physical checks, run `vectra install --dev` in the
[SoC RTL project](../examples/projects/soc/rtl/conanfile.py). The manifest
lists RTL checkouts, the CPU layout and all artifacts of the SRAMs and
technology library, including their models. Run `vectra rtl sources` separately
for the ordered HDL list.

## Prepared results

This [DFT stage](../examples/projects/soc/dft/dft-rtl) takes the SoC RTL as a
private input and publishes a directory of generated RTL.

```python
from vectra.api import PackageRecipe


class Dft(PackageRecipe):
    name = "demo.soc.dft.output"
    version = "1.3"
    types = ("dft-rtl",)
    outputs = "output.yaml"

    def requirements(self):
        self.build_input("demo.soc/1.0")
```

The project defines the name `dft_rtl` in [`output.yaml`](../examples/projects/soc/dft/dft-rtl/output.yaml).

```yaml
artifacts:
  dft_rtl: {directory: rtl}
```

## Outputs

Both recipe bases accept `outputs = "output.yaml"` or an inline mapping such
as `outputs = {"dft_rtl": {"directory": "rtl"}}`. A file path is relative to
the recipe directory. Only the YAML form uses the top-level `artifacts` key.

`artifacts` is a nonempty mapping. Each key is a name chosen by the producer
and used by consumer scripts in `inputs.yaml`. Names cannot be blank, contain
`/` or equal `.` or `..`. Each value selects files or one directory.

```yaml
artifacts:
  dft_rtl: {directory: rtl}
  netlist: {path: build/top.v, destination: generated/top.v}
  liberty: "build/*.lib"
  report: {path: reports/timing.txt, required: false}
  gds: {path: /nfs/cpu.gds, external: true}
```

| Field | Default | Meaning |
| --- | --- | --- |
| `path` | Required for files | A file or glob. A plain string is shorthand for `{path: …}`. Matches are sorted. |
| `required` | `true` | If `false`, a missing file or unmatched glob produces an empty list. |
| `destination` | Original relative path for packaged files | Set the stored name of a single file. Globs cannot use this field. |
| `external` | `false` | Use an absolute path on shared storage such as NFS. Both producer and consumer need access. Only the path is published. |
| `directory` | Required for a directory | Use this field alone. Give a literal, relative subdirectory containing at least one regular file. |

Unknown fields are rejected. Local paths and destinations must stay inside
their respective project and package directories. Directory outputs include
nested files and reject symlinks. Keep logs and temporary files elsewhere.

## Publishing artifacts

1. After changing requirements, run `vectra lock` and commit `conan.lock`.
   For DFT, run `vectra install` and read `sources.f` from the
   [synth_rtl directory](#synthesis-inputs) listed in `inputs.yaml`.
2. Run the DFT script. In this example it writes `rtl/lib/scan_pkg.sv`,
   `rtl/dft.sv` and `rtl/sources.f`. The DFT and synthesis scripts agree that
   `sources.f` lists paths relative to `rtl/` in compilation order.
3. Run `vectra --remote NAME publish`. Vectra resolves the declared outputs,
   checks the lock for pinned recipe revisions and resolves the Conan graph
   without dev inputs. Editable dependencies in that graph block publication.
4. Vectra uses Conan `export-pkg` to package the prepared files. It checks for
   conflicting paths and changes to files during copying. Every regular file
   under `rtl/` goes into the binary, even if omitted from `sources.f`.
   Publication skips DFT execution and neither requires nor parses `sources.f`.
5. Vectra uploads the result to the configured remote. Repeating an identical
   publication reuses the release. For this DFT package, change the version
   if the recipe revision changes or a binary for the same package ID changes.

The exported recipe contains `conanfile.py` and `conandata.yml`. The latter
records package types, direct host dependencies with recipe revisions, relative file names,
artifact roles, external paths and optional `payload` metadata. The `dft_rtl`
role records only `directory: rtl`. The binary preserves the directory tree
under `artifacts/rtl/`. For example, `rtl/lib/scan_pkg.sv` becomes
`artifacts/rtl/lib/scan_pkg.sv`. The project's `output.yaml`, `conan.lock` and DFT scripts
stay in the project unless explicitly selected as outputs.

## Dependency installation

Run `vectra install` in the consuming project. Vectra resolves paths from the
installed package or the local workspace. The generated DFT output needs no
`sources.yaml`. Vectra exposes the whole directory as one path.

A synthesis recipe that calls `self.build_input("demo.soc.dft.output/1.3")`
gets this entry in its own `inputs.yaml` (abbreviated).

```yaml
inputs:
  dft-rtl:
    - ref: "demo.soc.dft.output/1.3#abc123"
      name: demo.soc.dft.output
      types: [dft-rtl]
      version: "1.3"
      direct: true
      revision: abc123
      scope: build
      artifacts:
        dft_rtl: [/cache/artifacts/rtl]
```

Run the consuming tool with the `dft_rtl` directory as its working directory
and pass `-f sources.f`. The list works across Conan caches and local workspaces.

Each group lists dependencies before consumers, with each package appearing
once per type. Shared dependencies retain their order even when intermediate
packages have different types. The root recipe itself is excluded.

Direct inputs include runtime and private build requirements, plus development
requirements with `--dev`. Below each direct input Vectra follows only runtime
edges. If CPU uses SRAM privately during its build, a consumer of CPU gets no
SRAM entry through that edge. If CPU requires SRAM at runtime, the consumer
gets SRAM in every group declared by SRAM.

Use `direct` to select the project's own inputs. `scope` reflects Conan's
effective requirement for the current project. Entries may include
`revision`, `source` and `binary_ref`. The RTL source list follows only RTL
branches and applies the [selected target](sources-yaml.md#dependency-targets).

Paths are local to the installation. Each successful `vectra install`
rewrites the manifest, even when the selection is empty (`inputs: {}`).

## Synthesis inputs

When a DFT or synthesis project uses `PackageRecipe` and directly requires
the RTL of a `hard-macro`, `vectra install` prepares a local `sources.f`
for that input. For example, the [DFT recipe](../examples/projects/soc/dft/dft-rtl/conanfile.py)
gets this entry in `inputs.yaml` (abbreviated).

```yaml
inputs:
  rtl:
    - name: demo.soc
      types: [rtl, hard-macro]
      direct: true
      scope: build
      source: /cache/soc/source
      artifacts:
        synth_rtl: [/project/.vectra/rtl/demo.soc]
```

The list matches `vectra rtl sources --input demo.soc -t synth`. It includes
the selected transitive RTL, including nested macros and memories.
The macro must declare `synth`. Its RTL inputs must declare the
[requested dependency targets](sources-yaml.md#dependency-targets).
The list uses absolute paths into the current cache, workspace and shared
storage. Run `vectra install` again after changing the file selection or
moving to another machine. The published package stays unchanged.

Each direct macro gets its own directory under `rtl/<package-name>/` next
to `inputs.yaml`, including with `--output-dir`. The artifact name
`synth_rtl` is reserved for that directory. Consumers can use `sources.f`
from either `synth_rtl` or the DFT producer's `dft_rtl` directory.
For an `RtlRecipe` project, file lists remain on demand.

See the [example projects](../examples/projects) and their
[publication order](../tests/test_install.py).
