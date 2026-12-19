# Recipes

[API reference](README.md) · [Choosing a recipe](../flow-design.md#choose-a-recipe) · [Tool contexts](runtime.md)

Import the recipe bases from `vectra.api.recipes`. Define the
flow's reusable types in Python. A project's `conanfile.py` subclasses a
type and supplies the package coordinates and concrete dependencies.

## Component

A flow declares the primary stage and, optionally, one final stage.
Intermediate stages and side branches can live in independent Python
packages. A project connects them through `upstream`.

```python
from vectra.api.recipes import Component
from vectra_rtl.recipes import RTL
from vectra_stub_flow.be.stages import PnR

design = Component(primary=RTL, final=PnR)
```

By default a downstream package is named `<component>-<stage>`. Pass
`package_name=your_function` to apply the same naming rule during
publication, upstream resolution and dependency selection. The function
takes the component name and the stage name and returns a Conan name.

## StageRecipe

Set `component_type` to the flow's `Component`. The recipe defaults to
its primary stage. A primary owns the component name, version and shared
dependencies. A single-stage component also uses that result as its final.

```python
from vectra.api.recipes import Component, StageRecipe
from vectra.api.runtime import Artifact, Package, Stage, StageContext


class VectorFiles(Package):
    schema_version = "1.0"
    smoke = Artifact("smoke.hex")


class Vectors(StageRecipe):
    component_type = Component(primary=Stage("vectors", VectorFiles, StageContext))
    name = "controller-vectors"
    version = "1.0"
    artifacts = {"smoke.hex": "vectors/smoke.hex"}
```

Publish these declared files with `ctx.publish()`. A primary that generates
files can supply a [transformation](../advanced/stages.md#generated-rtl).

For a downstream recipe, select the stage explicitly. The same synthesis
result can feed either PnR or a scan script generator.

```python
from vectra_stub_flow import HardMacro


class Recipe(HardMacro.StageRecipe):
    stage = HardMacro.PnR
    component = "demo-cpu"
    version = "3.0"
    upstream = {HardMacro.Synthesis: "2.1"}
```

| Declaration | Purpose |
| --- | --- |
| `stage` | Concrete stage object. Defaults to `component_type.primary` when declaring a component type. |
| `component` | Conan name of the owning primary for a downstream stage |
| `upstream` | Direct predecessors mapped to exact versions, optionally including recipe revisions |
| `requires_packages` | Shared components or private resources on a primary, private resources on other stages |
| `component_results` | Primary-only requests mapping dependency names to stages and versions or `"latest"` |

Use `StageContext.validate_inputs()` for flow-specific rules. Only a primary
can call [`lock_components(catalog)`](stages.md). Its `stage_lockfile` points
to `components.lock` beside the recipe.

## PackageRecipe

All recipes inherit this base. Use it directly for standalone resources.
Map published names to source paths in `artifacts`. List names that refer
to shared storage in `external_names`. Set `payload` for JSON metadata and
`track_sources` to record Git coordinates for development on any stage.
The [typed result](runtime.md#package) controls what a tool receives.
`lockfile` points to `conan.lock`.

`dependency_packages(catalog)` resolves direct inputs and returns a mapping
from declared `Ref` to fetched `Record`. For typed access in a tool use
[RecipeContext](runtime.md#recipecontext).

```python
from pathlib import Path

from vectra.api.catalog import Catalog
from vectra.api.recipes import PackageRecipe
from vectra.api.records import Record


def publish_vectors(catalog: Catalog, recipe: PackageRecipe, path: Path) -> Record:
    return recipe.publish(catalog, files={"smoke.hex": path})
```

`publish(catalog, *, files=None, payload=None, external_names=None)`
publishes prepared outputs and returns a `Record`. Omit `files` to use the
recipe's artifacts. For supplied files, pass external names explicitly and
use absolute paths on shared storage. Only standalone resources use this method.
Publish all stages, including the primary, through
[StageContext.publish](runtime.md#stagecontext) or [run_stage](runtime.md#run_stage).
The context records the exact inputs used.

## RtlModelsRecipe

Use `vectra_rtl.recipes.RtlModelsRecipe` for a component that contributes
models alongside other artifacts. Declare a primary stage with its own
`Package` subclass. With `track_sources = False`, publish model files under
`rtl/` or supply `rtl/sources.yaml`. For models in Git set `track_sources = True`
and keep `sources.yaml` alongside the recipe. A technology library is
[one example](../advanced/component-inputs.md#using-technology-and-sram-packages-in-a-stage).

## RtlRecipe

Import `RtlRecipe` from `vectra_rtl.recipes`. It supplies a default
`Stage("rtl", RtlPackage, RtlContext)`. To use a specialized result or context, set
`component_type = Component(primary=CustomRTL)`.

This primary tracks Git sources by default. Its RTL-specific `component_kind`
defaults to `"soft-ip"`. Use `"hard-macro"` or `"compiled-memory"` for a
macro with one fixed design top.
The RTL classification belongs to the add-on.

Override
`source_variables_hook(self, root)` to return a mapping of variable names
to strings for that component's `sources.yaml`. The hook receives the manifest
directory and its values take precedence over environment variables.
See [RTL inputs](rtl.md) and [source paths](../rtl/sources-yaml.md#paths-and-include-directories).

## Migrating a flow

Define one `Component` per component type. Set `component_type` on your
recipe bases and use `stage` on downstream recipes. Update tools to read
`ctx.stage` and pass stage objects to `dependency.result(...)`.

The lock and publication metadata formats are unchanged. Conan still loads
the Python imports in an exported recipe. Keep the matching flow environment
for releases that depend on removed imports, or republish their recipes and
refresh affected dependency locks.
