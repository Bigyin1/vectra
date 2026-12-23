# Recipes and project files

Inherit from `PackageRecipe` or `RtlRecipe` in `vectra.api`.
Each concrete recipe is a Conan recipe in its own directory. Several such
directories can share a Git repository.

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
    requires = ("demo.cpu.be.netlist/2.0", "demo.cpu.dft.scan/1.2")
    output_schema = "output.yaml"
```

Run `vectra lock` after editing dependencies, then commit `conan.lock`.
`vectra install` writes `.vectra/inputs.yaml`. Set `--output-dir` to change
its directory. Each group holds a list of direct packages. For example, a
manifest for a recipe that requires the layout above can contain this entry
with abbreviated paths and revisions.

```yaml
inputs:
  be.result:
    - ref: "demo.cpu.be.result/3.0#abc123"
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

Your script reads those inputs and prepares the output files. For fixed
paths, declare `artifacts = {"netlist": "build/top.v"}` in the recipe.
Use `payload` for optional JSON metadata. For patterns or optional files,
set `output_schema` to the name of a YAML file such as `output.yaml`.

```yaml
artifacts:
  gds: {path: cpu.gds}
  liberty: {path: "*.lib"}
  report: {path: reports/timing.txt, required: false}
```

Relative patterns select files under the recipe directory. Every required
pattern must match at least one file. For shared storage use an absolute
path with `external: true`. For example, `gds: {path: /nfs/cpu.gds, external: true}`
records a path that must stay accessible to consumers. Other files are copied
into the Conan package.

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
