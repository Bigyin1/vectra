# Recipes, outputs and inputs

A project can consume packages and publish a package of its own. Its recipe
connects both operations. Run `vectra install` to locate your dependencies,
run your tools, then use `vectra publish` to share the results.

| File | Who writes it | What it describes |
| --- | --- | --- |
| [`conanfile.py`](#conanfilepy) | The project author | The package name, version, types, dependencies and where to find its output declarations. |
| [`outputs.yaml`](#outputsyaml) | The producer, if needed | The files and directories to publish and the names scripts use to find them. |
| [`.vectra/inputs.yaml`](#inputsyaml) | `vectra install` in the consumer project | Which dependencies Conan selected and where their sources and artifacts are available locally. |

For example, the CPU team publishes a package of type `pnr`. Its
`outputs.yaml` gives the file `cpu.lef` the name `lef`. The SoC team
declares a dependency on that package. After installation, its scripts find
the file under `inputs.pnr` in the CPU entry's `artifacts.lef` list.

## `conanfile.py`

Give each package a directory with its own recipe and `conan.lock`. Related
packages can share a repository or live in separate repositories. Each has
its own version. Vectra assigns no special meaning to dots in package names.

Here is a shortened [CPU layout recipe](../examples/projects/cpu/backend/route/conanfile.py).

```python
from vectra.api import PackageRecipe


class Recipe(PackageRecipe):
    name = "demo.cpu.be.result"
    version = "3.0"
    pkg_types = ("pnr",)
    outputs = "outputs.yaml"

    def requirements(self):
        self.build_input("demo.cpu.be.netlist/2.0")
        # Other private inputs omitted.
```

| Field | Rule |
| --- | --- |
| `name`, `version` | Required. Together they identify the package, here `demo.cpu.be.result/3.0`. |
| `pkg_types` | Required. A list or tuple of distinct, nonempty strings without surrounding spaces. |
| `outputs` | Optional. A path to an output declaration or an inline mapping. Set it explicitly to select artifacts. |
| `track_sources` | Defaults to `True` for packages with type `rtl` and `False` otherwise. Set it explicitly to override the default. |
| `payload` | Optional JSON metadata, including nested objects and arrays. It stays in the published recipe metadata. |

### Package types

Each type creates a group in the consumer's `inputs.yaml`. For example,
`pkg_types = ("rtl", "techlib")` puts the same package and all its artifacts
in **both** groups. Choose names that make sense to your scripts.

Include `rtl` explicitly to enable RTL commands and source list collection.
The `--exclude-macros` option on `vectra rtl sources` skips `hard-macro` and
`compiled-memory` branches after installation. Shared inputs reached through
other branches remain in the file list.

<details>
<summary>Migrating an older recipe</summary>

Inherit from `PackageRecipe`, replace `types` or `component_kind` with
`pkg_types` and add `rtl` explicitly where needed. Republish packages that
lack `vectra.pkg_types` in `conandata.yml` and refresh consumer lockfiles.

</details>

### Dependency scopes

The **consumer** chooses the scope. The same CPU layout is optional for
[SoC RTL checks](../examples/projects/soc/rtl/conanfile.py) and required for
[SoC synthesis](../examples/projects/soc/backend/synth/conanfile.py).

| Scope | Declaration in the consumer | When it is available |
| --- | --- | --- |
| `runtime` | `requires = "demo.cpu/1.0"` | In this project and downstream consumers. |
| `build` | `self.build_input("demo.cpu.be.result/3.0")` in `requirements()` | A private input for preparing this project's result. |
| `dev` | `test_requires = "demo.cpu.be.result/3.0"` | In the working project with [development inputs enabled](cli.md#development-dependencies). |
| `tool` | `tool_requires = "generator/1.0"` | In Conan's build environment, outside RTL file lists and `inputs.yaml`. |

Use exact `name/version` or `name/version#revision` references for runtime,
build and dev inputs. Conan handles version ranges for `tool_requires`.
`self.build_input(ref)` is shorthand for `self.requires(ref, visible=False)`.
Use the full call to pass extra arguments such as `options`.

Run `vectra lock` after changing dependencies and commit `conan.lock`
alongside the recipe. The lock pins revisions. Installation translates
the selected packages into paths for the current machine.

### RTL checkout

For Git-backed RTL, keep [`sources.yaml`](sources-yaml.md) alongside the
recipe. A package that shares only its Git sources can omit `outputs`.
Publish from a clean checkout with the commit available at the configured origin.

- **Git and generated files.** Keep `track_sources = True`, declare generated
  files in `outputs` and refer to them using
  [`${PACKAGE_ROOT}`](sources-yaml.md#generated-rtl-alongside-git-sources).
- **Packaged RTL.** Set `track_sources = False` and declare the files to
  package. Vectra automatically includes `rtl/sources.yaml` if present.
  See the [memory](../examples/projects/sram-256x32) and
  [technology library](../examples/projects/techlib) recipes.

## `outputs.yaml`

The producer sets `outputs = "outputs.yaml"` in the recipe. Vectra resolves
the manifest and local file paths relative to the **recipe directory**.
The [CPU layout manifest](../examples/projects/cpu/backend/route/outputs.yaml)
declares five artifacts.

```yaml
artifacts:
  gds: {path: cpu.gds}
  lef: {path: cpu.lef}
  liberty: {path: cpu.lib}
  netlist: {path: routed.v}
  atpg: {path: atpg.txt}
```

Each key under `artifacts` is a **role**. Consumers use this name even if
the producer changes the file's location. Choose a nonblank name without
`/` and avoid `.` and `..`. The mapping must contain at least one role.

For a small package, the recipe can instead declare
`outputs = {"lef": "cpu.lef"}` directly. Only the YAML form uses the
top-level `artifacts` key.

### Selecting files and directories

| Selection | Example value for a role | What the consumer receives |
| --- | --- | --- |
| Single file | `"cpu.lef"` or `{path: cpu.lef}` | A list containing one file path. |
| Glob | `{path: "timing/*.lib"}` | A sorted list of matching files. |
| Optional file or glob | `{path: reports/timing.txt, required: false}` | An empty list if nothing matched. By default, missing files fail publication. |
| Renamed file | `{path: build/top.v, destination: netlist/top.v}` | A path ending in `netlist/top.v`. Only a single literal file can set `destination`. |
| Shared storage | `{path: /nfs/cpu.gds, external: true}` | The absolute path. Both teams need access to the file. Vectra stores only the path. |
| Directory | `{directory: rtl}` | A list containing one directory path. The complete file tree is packaged. |

Unknown fields are rejected. Paths are relative to the recipe directory unless
`external: true` selects shared storage. A packaged file keeps its relative
path by default. Local paths and destinations cannot escape their roots.
Use `directory` alone with a literal relative subdirectory. At publication
it must contain at least one regular file and no symlinks. Keep logs and
temporary files outside that directory.

### Publishing artifacts

1. Run `vectra install` if your tools need dependency paths. Run your own
   tools to produce the files declared in `outputs.yaml`.
2. Run `vectra --remote NAME publish`. Vectra checks the selected outputs
   and lock, resolves dependencies without dev inputs and rejects active
   workspace replacements in the publication graph.
3. Conan packages the prepared files under `artifacts/`, preserving relative
   paths unless a destination is specified. Vectra checks for path conflicts
   and changes during copying. The CPU's `cpu.lef` becomes `artifacts/cpu.lef`.
4. Vectra uploads the package or reuses an identical release. For the CPU
   layout, publish a new version if the recipe revision changes or the files
   change for the same Conan package ID.

The exported recipe contains `conanfile.py` and `conandata.yml`. The latter
records package types, direct host dependencies with revisions, artifact
roles, file locations, optional Git coordinates and `payload`. The consumer
can install the result without the producer's `outputs.yaml`, lockfile or
build scripts.

## `inputs.yaml`

Run `vectra install` in the **consumer** project. It writes
`.vectra/inputs.yaml` by default. Use `--output-dir DIR` to write
`DIR/inputs.yaml` instead. Each successful install replaces the file, even
when there are no inputs (`inputs: {}`). Keep this file local. Edit the recipe
and refresh the lock before reinstalling to change dependencies.

### Dependency installation

The [SoC RTL recipe](../examples/projects/soc/rtl/conanfile.py) declares
`test_requires = "demo.cpu.be.result/3.0"`. Run `vectra install --dev` to
include that package. Here is an excerpt with shortened paths and revision.

```yaml
inputs:
  pnr:
    - ref: "demo.cpu.be.result/3.0#abc123"
      name: demo.cpu.be.result
      version: "3.0"
      revision: abc123
      pkg_types: [pnr]
      scope: dev
      direct: true
      artifacts:
        gds: [/cache/artifacts/cpu.gds]
        lef: [/cache/artifacts/cpu.lef]
        liberty: [/cache/artifacts/cpu.lib]
        netlist: [/cache/artifacts/routed.v]
        atpg: [/cache/artifacts/atpg.txt]
```

For a physical check, select the entry in `inputs.pnr` whose `name` is
`demo.cpu.be.result` and read `artifacts.lef[0]`. Other packages may share
the same type, so the first entry in the group need not be the CPU.

| Entry field | Meaning |
| --- | --- |
| `ref`, `name`, `version`, `revision` | The selected recipe reference and its parts. `revision` appears when available. |
| `binary_ref` | The exact Conan binary reference, when available. |
| `pkg_types` | All types declared by the producer. |
| `scope`, `direct` | The effective scope in this project and whether the project depends on the package directly. |
| `artifacts` | A mapping from role to a list of local paths. A package with no declared artifacts has `{}`. |
| `source` | The source directory, when available. For RTL, a packaged `rtl/sources.yaml` takes precedence over the Git checkout. |

Run `vectra install` again without `--dev` in the SoC RTL project. The CPU
layout disappears from the manifest because it is a dev input. The CPU RTL
remains as a runtime dependency. In the synthesis project, the recipe uses
`self.build_input("demo.cpu.be.result/3.0")`, so a regular install includes
the same layout with `scope: build`.

### Which packages appear?

- Vectra includes direct runtime and private build inputs, plus the working
  recipe's dev inputs with `--dev`. It excludes the working recipe itself.
- Below each direct input, Vectra follows runtime dependencies. A private
  build dependency stays private even if Conan needs its recipe to resolve the graph.
- Each group lists dependencies before consumers, once per package per type.
  The ordering holds across intermediate packages of other types.
- Paths can point into the Conan cache, a [workspace checkout](cli.md#workspace)
  or shared storage. A directory role always yields one path.

### Synthesis inputs

`vectra install` does not generate RTL file lists or require a `synth` target.
For an RTL input with a source manifest, select it by package name and target.

```sh
vectra rtl sources --input demo.soc -t synth -o soc.f
```

This command can run before installation. It uses the consumer's locked
graph and options, with the selected input as the root of the
[RTL target selection](sources-yaml.md#dependency-targets). You can select
a transitive RTL input, add `--dev` for development packages or use
`--format yaml` for structured output. Regenerate the list after moving a project.

### Self-contained RTL package

A producer can bundle its HDL and a relative `sources.f` under `rtl/` with
`outputs = {"rtl": {"directory": "rtl"}}` and `track_sources = False`.
Declare any dependencies incorporated into the bundle with `self.build_input`
if consumers no longer need them separately.

The consumer runs its tool from the directory in `artifacts.rtl[0]`
with `-f sources.f`.
This arrangement needs no `sources.yaml`. The producer writes the file list
and controls its order. Vectra packages all files in the directory without
parsing the list.

See the [example projects](../examples/projects) and their
[publication order](../tests/test_install.py).
