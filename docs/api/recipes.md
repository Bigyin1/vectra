# Recipes

[API reference](README.md) · [Choosing a recipe](../flow-design.md#choose-a-recipe) · [Tool contexts](runtime.md)

Import the recipe bases from `vectra.api.recipes`. Define the
flow's reusable types in Python. A project's `conanfile.py` subclasses a
type and supplies the package coordinates and concrete dependencies.

## ComponentRecipe

A primary package can expose files directly. This example publishes test
vectors from the recipe directory and needs no downstream stage.

```python
from vectra.api.recipes import ComponentRecipe


class Vectors(ComponentRecipe):
    name = "controller-vectors"
    version = "1.0"
    artifacts = {"smoke.hex": "vectors/smoke.hex"}
```

- `requires_packages` lists shared requirements.
- `ComponentRecipe` extends `StageRecipe` and marks the primary role. Set
  `definition` to a `Stage` for either role. Omitting it on a primary gives
  `Stage("identity", Record, StageContext)`. Use `ctx.publish()` to publish
  its declared artifacts directly. It has no transformation to run.
- `final_stage` selects one default result. Omitting it uses the primary stage.
- `component_results` maps each dependency name to stages and versions.
  Use `Stage` objects as keys and exact version strings or `"latest"`
  as values.
  `stage_lockfile` is the path to `components.lock` beside the primary recipe.
- [`lock_components(catalog)`](stages.md) creates or validates that snapshot without
  fetching artifact archives.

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
`Stage("rtl", RtlPackage, RtlContext)`. Override `definition` to use a
specialized result type or context.

This primary tracks Git sources by default. Its RTL-specific `component_kind`
defaults to `"soft-ip"`. Use `"hard-macro"` or `"compiled-memory"` for a
macro with one fixed design top.
A generic `ComponentRecipe` needs no RTL classification.

Override
`source_variables_hook(self, root)` to return a mapping of variable names
to strings for that component's `sources.yaml`. The hook receives the manifest
directory and its values take precedence over environment variables.
See [RTL inputs](rtl.md) and [source paths](../rtl/sources-yaml.md#paths-and-include-directories).

## StageRecipe

A typed recipe binds a [Stage](runtime.md#stage) to a project. The flow
sets `component_recipe` to the owning component's recipe class and
`definition` to the stage object. The project supplies these fields.

| Declaration | Purpose |
| --- | --- |
| `component` | Full Conan name of the owning primary |
| `upstream` | Stage objects mapped to exact versions, optionally including recipe revisions |
| `requires_packages` | Private packages used by the stage code |

Use `StageContext.validate_inputs()` to check the selected inputs. Override
`package_name(component, stage)` on the component recipe to change the default
`<component>-<stage>` naming rule for both publication and selection.

See the [stage example](../advanced/stages.md) for a complete declaration.
