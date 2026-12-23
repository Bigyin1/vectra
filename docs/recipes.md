# Recipes and project files

Inherit from `PackageRecipe` or `RtlRecipe` in `vectra.api`.
Each concrete recipe is a Conan recipe in its own directory. Several such
directories can share a Git repository.

## Dependency scopes

Choose the scope on each Conan requirement. The same CPU layout can be a
development input for [SoC RTL](../examples/projects/soc/rtl/conanfile.py)
and a private build input for [synthesis](../examples/projects/soc/backend/synth/conanfile.py).

| Scope | Recipe declaration | When Vectra uses it |
| --- | --- | --- |
| `runtime` | `requires = "demo.cpu/1.0"` | The current project and its consumers need this package, including its public dependencies. |
| `build` | `self.build_input("demo.cpu/1.0")` in `requirements()` | A local stage needs this input to prepare a result. Its consumers do not inherit the input. |
| `dev` | `test_requires = "demo.vip/1.0"` | The working project needs a verification package for simulation or an explicit `--dev` run. |
| `tool` | `tool_requires = "generator/1.0"` | Conan resolves the executable in the build context. It stays out of RTL lists and `inputs.yaml`. |

Both recipe bases provide `self.build_input(ref)` as shorthand for
`self.requires(ref, visible=False)`. Use the full Conan call when you need
additional arguments such as `options`.

Private build inputs are data in the Conan **host** context. For example,
DFT can read a private CPU RTL package and all its public RTL dependencies.
A consumer of the published DFT result can still fetch the private recipes
during resolution. With Conan's default binary skipping it can use the
result without downloading the private archives or cloning their sources.
A workspace with editable packages may need more files.

Run `vectra lock` after changing any requirement. The lock includes the
working recipe's development dependencies and their public dependencies.
Conan reports conflicting versions, including conflicts with verification
packages. A test requirement does not contribute to the project's package ID.
Vectra leaves version resolution and package IDs to Conan.

`vectra publish` skips development dependencies and omits them from the
resolved requirements in `conandata.yml`. The exported Python recipe still
contains its declarations. Vectra uses Conan 2.35's experimental
`tools.graph:skip_test` setting to skip test requirements of dependencies,
including during local simulation. Running Conan directly without those
settings can resolve a different graph.

## Dependency installation

Both `vectra install` and `vectra sources` run Conan install once for the
consumer, with its options, workspace and lockfile. Conan can download
transitive packages and Git checkouts on the first run. Subsequent runs reuse
the Conan cache. For RTL, `vectra install` stops after Conan installs the
dependencies. For other recipes, Vectra reads artifact metadata only for
direct inputs and writes `inputs.yaml`. RTL filters such as
`--exclude-macros` affect the file list after installation.

Use `vectra sources --input demo.cpu` to select a direct RTL dependency
within the same resolution. This preserves options set by the consumer.
`vectra tree` and `vectra publish` use the Conan graph directly, without
installing dependency binaries or opening their artifact manifests.

## RTL checkout

```python
from vectra.api import ComponentKind, RtlRecipe


class Controller(RtlRecipe):
    name = "demo.controller.rtl"
    version = "1.1"
    component_kind = ComponentKind.HARD_MACRO
    requires = ("demo.stdlib/1.0", "demo.cpu/1.0")
```

`RtlRecipe` tracks Git sources by default. Publish from a clean checkout
with the commit available at the configured Git origin. Consumers resolve the
manifest relative to the recipe directory within that checkout.
`vectra install` downloads inputs without reading the local `sources.yaml`.
`vectra sources` follows RTL dependencies in topological order.

Use `component_kind = ComponentKind.HARD_MACRO` to allow physical tools
to leave a macro out of the RTL list with `--exclude-macros`. The default is
`ComponentKind.SOFT_IP`.

Override `source_variables_hook(self, root)` to return a mapping of variable
names to strings for this recipe's `sources.yaml`. The hook receives the
manifest directory as a `pathlib.Path`. Its values override environment
variables for this recipe only.

[Memory](../examples/projects/sram-256x32) and [technology](../examples/projects/techlib)
recipes use `track_sources = False` and package their models, `rtl/sources.yaml`
and physical files together. The model paths in the manifest are relative
to its directory. The package can provide both RTL inputs and physical artifacts.

## Prepared results

```python
from vectra.api import PackageRecipe


class Layout(PackageRecipe):
    name = "demo.cpu.be.result"
    version = "3.0"
    outputs = "output.yaml"

    def requirements(self):
        self.build_input("demo.cpu.be.netlist/2.0")
        self.build_input("demo.cpu.dft.scan/1.2")
```

Run `vectra lock` after editing dependencies, then commit `conan.lock`.
`vectra install` writes `.vectra/inputs.yaml`. Set `--output-dir` to change
its directory. Each group holds a list of direct packages. For example, a
manifest for a recipe that uses the layout as a private build input can contain this entry
with abbreviated paths and revisions.

```yaml
inputs:
  be.result:
    - ref: "demo.cpu.be.result/3.0#abc123"
      scope: build
      binary_ref: "demo.cpu.be.result/3.0#abc123:abc456#abc789"
      artifacts:
        gds: [/cache/artifacts/cpu.gds]
        liberty: [/cache/artifacts/slow.lib, /cache/artifacts/fast.lib]
        report: []
```

The group key is the part after `namespace.component`. For `demo.cpu.rtl`
the key is `rtl`. For names with no suffix, RTL packages go under `rtl`
and other packages under `packages`. Entries can also carry `source` for a
checkout or editable directory. Treat the absolute paths as local to this
installation. Refresh the manifest after changing the workspace or cache.

## Outputs

Your script reads the inputs and prepares the output files. Set `outputs`
on either recipe base. Each key names a result in the consumer's
`inputs.yaml`. A path string is shorthand for a selection with just `path`.

```python
outputs = {
    "gds": "cpu.gds",
    "liberty": "*.lib",
    "report": {"path": "reports/timing.txt", "required": False},
}
```

For a separate manifest, set `outputs = "output.yaml"` in the recipe.
The equivalent file uses the same selections under `artifacts`.

```yaml
artifacts:
  gds: cpu.gds
  liberty: "*.lib"
  report: {path: reports/timing.txt, required: false}
```

- Paths are relative to the recipe directory. A glob contributes all
  matching files in sorted order. A required selection must match at least
  one file at publication. An absent optional result gives an empty list.
- Files keep their relative paths in the package. To rename a single file,
  use `netlist: {path: build/top.v, destination: generated/top.v}`.
  The consumer still looks up `netlist`. A glob cannot set `destination`.
- For shared storage, use `gds: {path: /nfs/cpu.gds, external: true}`.
  Vectra stores the absolute path and checks it at installation.
- Use `payload` for optional JSON metadata.

When migrating a recipe, rename `output_schema` to `outputs`. The YAML file
can stay as it is. For an old `artifacts` mapping, choose a result name for
each file and use `destination` if its packaged path differs from its source.

Run `vectra --remote NAME publish` when the files are ready.
Publication uses the lockfile and rejects editable inputs. It does not run
a build, elaborate the design or infer additional dependencies.

## Worked example

The [example projects](../examples/projects) contain small prepared results.
The [integration test](../tests/test_install.py) publishes them to a temporary
Conan server, then installs the SoC in a fresh cache. It uses this order.

1. Publish `stdlib/rtl`, `irq-router/rtl`, `techlib`, the two SRAMs and `backend-scripts`.
2. For `cpu`, publish `rtl`, `dft/dft-rtl`, `backend/synth`, `dft/scan-tcl`,
   `backend/route` and `dft/dft-sim`.
3. Repeat for `soc`. Its backend lists the CPU layout and both memories directly.
