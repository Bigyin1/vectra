# Using another component’s results

[Flow development](README.md) · [SoC example](../stub-flow.md#soc-dependencies) · [Selecting results](selection.md)

A stage can consume both earlier results of its own component and artifacts
from other components. For example, the SoC and CPU are both hard macros.
The SoC PnR stage needs the SoC synthesis netlist and the CPU layout.

## Choose the input by its origin

Inside the SoC PnR stage, `context` is the `StageContext` instance.
The SoC primary recipe declares the CPU in `requires_packages` and requests
its layout in `component_results`. The stage asks for the package types it
needs and reads the relevant files through their properties.

```python
from vectra_stub_flow.be.packages import NetlistPackage
from vectra_stub_flow.packages import PhysicalLayout

soc_netlist = context.upstream.one(NetlistPackage).netlist
layouts = context.components.all(PhysicalLayout)
liberty = [package.liberty for package in layouts]
lef = [package.lef for package in layouts]
gds = [package.gds for package in layouts]
```

- `upstream.one` reads a direct predecessor named in the current
  recipe's `upstream`. Here it returns the SoC's own synthesis result.
- `components.all` returns matching packages in component order. Here it
  returns the CPU PnR result and the two SRAM primaries. All three expose
  the same layout properties. Both CPU variants expose `routed_netlist`.
  Only `BackendResultPackageWithScan` adds `atpg_simulation_data`.

The [stub stages](../../examples/stub-flow/src/vectra_stub_flow/be/stages.py)
share these lookups through [`PhysicalInputs`](../../examples/stub-flow/src/vectra_stub_flow/components/physical.py).
Synthesis uses Liberty and LEF. PnR adds GDS. Technology views come
from `context.components.all(TechnologyLibrary)`.

## Read an intermediate result

A tool can read the CPU synthesis result directly with
`context.components["demo-cpu"].result(HardMacro.Synthesis)`. Vectra follows the history of the selected CPU
PnR package. If PnR 3.2 used Synth 2.1, the tool gets Synth 2.1 even when
a newer netlist exists. To use synthesis on its own, the primary can
request `component_results = {"demo-cpu": {HardMacro.Synthesis: "latest"}}`.
An intermediate stage outside the selected histories needs its own entry.
See [CPU branches](../stub-flow.md#cpu-branches).

## Reuse the inputs in a local tool

`RtlContext` provides the same `components` mapping. For example,
[physical lint](stub-run.md#check-soc-inputs) can use
`context.sources("soc", target="lint", exclude_macros=True)` and the
Liberty and LEF paths above. Shared RTL remains available through other
dependency paths. `SourceList.macro_inputs` records each excluded macro's
kind and Conan package ID. Ordinary simulation can use the RTL models
without selecting downstream results.

## Technology and SRAM recipes

`vectra_stub_flow.component_recipes` provides `TechnologyLibraryRecipe` and
`CompiledMemoryRecipe`. List the model files relative to `rtl/` in
`rtl_models`. In `rtl/sources.yaml`, each SRAM example declares its logical
top in `targets.synth.tops` and supplies one RTL model.

When the models live on NFS, list their absolute paths in `rtl/sources.yaml`.
List only the model files you want to embed in `rtl_models`. Leave it empty
if all models come from NFS. [Paths and include directories](../rtl/sources-yaml.md#paths-and-include-directories)

```python
from vectra_stub_flow.component_recipes import CompiledMemoryRecipe


class Recipe(CompiledMemoryRecipe):
    name = "sram-256x32"
    version = "1.0"
    rtl_models = ("sram_256x32.sv",)
    requires_packages = ("techlib/1.0",)
```

By default, the physical files are named `<component>.lib`, `<component>.lef`,
and `<component>.gds` and live next to `conanfile.py`. Use
`views = PhysicalViews(...)` to set `liberty`, `lef`, and `gds` to other paths
relative to the recipe. For a view on NFS, supply its absolute path and mark it
in `external`, for example `external=frozenset({PhysicalView.GDS})`.
`vectra-stub-rtl publish` stores a reference to that file. Consumers use the same
properties for packaged and external views. [Technology recipe](../../examples/stub-flow/projects/techlib/conanfile.py) · [SRAM recipe](../../examples/stub-flow/projects/sram-256x32/conanfile.py)

## Using technology and SRAM packages in a stage

Both RTL checks and downstream tools use the same context API. Inside
a stage, `context` is the tool’s `StageContext`. Vectra finds the exact primary
through its upstream inputs.

```python
from vectra_stub_flow.packages import CompiledMemoryPackage, TechnologyLibrary
from vectra_rtl import source_list

libraries = context.components.all(TechnologyLibrary)
memories = context.components.all(CompiledMemoryPackage)

for library in libraries:
    liberty, lef, gds = library.liberty, library.lef, library.gds
    models = source_list(context.catalog, library.ref, "demo_inverter", target="verif")
```

The technology library has its own `technology` stage, `TechnologyLibrary`
package and schema version. Its recipe uses the add-on to expose models to RTL
consumers. A request for `RtlPackage` does not select the library. Reading
the physical views requires no model checkout.

Memory packages provide the same physical properties.
`memory.sources(context.catalog, target="verif")` returns the verification inputs for
the logical top recorded at publication.
