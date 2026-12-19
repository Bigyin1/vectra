# Using another component’s results

[Flow development](README.md) · [SoC example](../stub-flow.md#soc-dependencies) · [Selecting results](selection.md)

A stage can consume both earlier results of its own component and artifacts
from other components. For example, the SoC and CPU are both hard macros.
The SoC PnR stage needs the SoC synthesis netlist and the CPU layout.

## Choose the input by its origin

Inside the SoC PnR stage, `context` is the `StageContext` instance.
The SoC primary recipe declares the CPU in `requires_packages`. The CPU
primary declares PnR as its final stage.

```python
from vectra_stub_flow import HardMacro

soc_netlist = context.upstream[HardMacro.Synthesis].netlist
cpu = context.components["demo-cpu"]
layout = cpu.result(HardMacro.PnR)
liberty, lef, gds = layout.liberty, layout.lef, layout.gds
```

The [stub stages](../../examples/stub-flow/src/vectra_stub_flow/be/stages.py)
share [PhysicalInputs](../../examples/stub-flow/src/vectra_stub_flow/components/physical.py).
It stops traversal at macro and memory boundaries and reads their concrete
results. Synthesis uses Liberty and LEF. PnR adds GDS.

## Read an intermediate result

A tool can read the CPU synthesis result directly with
`context.components["demo-cpu"].result(HardMacro.Synthesis)`. Vectra follows the history of the selected CPU
PnR package. If PnR 3.2 used Synth 2.1, the tool gets Synth 2.1 even when
a newer netlist exists. An independent request for synthesis must agree
with the selected layout. A side branch needs its own entry.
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
from vectra_stub_flow.components.physical import PhysicalInputs
from vectra_rtl import source_list

libraries = PhysicalInputs(context).libraries
for library in libraries:
    liberty, lef, gds = library.liberty, library.lef, library.gds
    models = source_list(context.catalog, library.ref, "demo_inverter", target="verif")
```

The technology library has its own `technology` stage, `TechnologyLibrary`
package and schema version. Its recipe uses the add-on to expose models to RTL
consumers. Reading
the physical views requires no model checkout.

Memory packages provide the same physical properties.
`memory.sources(context.catalog, target="verif")` returns the verification inputs for
the logical top recorded at publication.
