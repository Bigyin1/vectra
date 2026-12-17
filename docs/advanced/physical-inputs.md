# Using physical views in an RTL tool

[Flow development](README.md) · [Selecting results](selection.md)

Functional simulation can import a hard macro or compiled memory's behavioral
RTL model. For physical lint, the flow can exclude macro RTL branches and
retrieve the corresponding Liberty and LEF views. Shared RTL still contributes
files when reachable through another branch. Physical implementation can
retrieve the same macros' GDS views. Use `context.dependencies(TechnologyLibrary)`
for direct technology libraries. With `exclude_macros=True`,
`SourceList.macro_inputs` maps each visible macro reference to its component
kind and resolved Conan package ID.

Each published hard macro uses its recorded logical top
with the files selected for the requested mode. The stub lint command requests
`lint`, falls back to `default` when needed, and accepts a top as a positional
argument.

```mermaid
---
config:
  layout: elk
  flowchart:
    curve: linear
  elk:
    lineHops: arc
---
flowchart LR
    rtl["Locked RTL release"]
    soft["Soft IP RTL"]
    model["Macro RTL model"]
    abstract["Macro Liberty and LEF"]
    sim["Functional simulation"]
    lint["Physical lint"]

    rtl --> sim
    rtl --> lint
    soft --> sim
    soft --> lint
    model --> sim
    abstract --> lint
```

## Resolve the inputs for physical lint

Given a `Catalog` and the SoC primary recipe, the stub flow can request
physical views from the [selected branch](selection.md).

```python
from vectra.api.runtime import RtlContext
from vectra_stub_flow.be.packages import BackendResultPackage
from vectra_stub_flow.packages import CompiledMemoryPackage

context = RtlContext(catalog, soc_recipe)
sources = context.sources("soc", target="lint", exclude_macros=True)
layouts = context.dependencies(BackendResultPackage, CompiledMemoryPackage)
liberty = [package.liberty for package in layouts]
lef = [package.lef for package in layouts]
```

`RecipeContext.dependencies()` is available in both `RtlContext` and
`StageContext`. It returns matching packages in component order and reuses
the graph and requested results for the current invocation. Calling
`context.dependencies(NetlistPackage)` fetches the synthesis result from
the same branch. A request for a stage bypassed by that branch fails.
Ordinary RTL simulation can call `context.testbench_sources()` without
looking up any downstream results.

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
a stage, `context` is the stage instance. Vectra finds the exact primary
through its upstream inputs.

```python
from vectra_stub_flow.packages import CompiledMemoryPackage, TechnologyLibrary

libraries = context.dependencies(TechnologyLibrary)
memories = context.dependencies(CompiledMemoryPackage)

for library in libraries:
    liberty, lef, gds = library.liberty, library.lef, library.gds
    models = library.sources(context.catalog, "demo_inverter", target="verif")
```

Memory packages provide the same properties.
`memory.sources(context.catalog, target="verif")` returns the verification inputs for
the logical top recorded at publication.
