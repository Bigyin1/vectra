# Recipes

[API reference](README.md) · [Choosing a recipe](../flow-design.md#choose-a-recipe) · [Tool contexts](runtime.md)

Import the recipe bases and `one_of` from `vectra.api.recipes`. Define the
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

- `component_kind` is optional. `requires_packages` lists shared requirements.
- `stage_recipes()` returns the available stage recipe classes. Set
  `final_stage` to the key of the result consumers should select. Its empty
  default keeps a primary-only dependency out of the stage plan.
- `stage_constraints` maps dependency names to required stage versions.
  `stage_lockfile` is the path to `components.lock` beside the primary recipe.
- `stage_inputs(catalog)` returns primary dependency references and their
  Conan package IDs without fetching artifacts.

## PackageRecipe

All recipes inherit this base. Use it directly for standalone resources.
Map published names to source paths in `artifacts`. List names that refer
to shared storage in `external_names`. Set `payload` for JSON metadata and
`track_sources` to record a Git checkout. `lockfile` points to `conan.lock`.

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

`publish(catalog, *, files=None, payload=None, external_names=None, dependencies=None, selected_stages=None)`
publishes prepared outputs and returns a `Record`. Omit `files` to use the
recipe's artifacts. For supplied files, pass external names explicitly and
use absolute paths on shared storage. `dependencies` checks the exact input
references against the locked graph. `selected_stages` records results used
by a downstream stage. [run_stage](runtime.md#run_stage) handles both for a tool.

## RtlRecipe

This primary tracks Git sources by default. Override
`source_variables_hook(self, root)` to return a mapping of variable names
to strings for that component's `sources.yaml`. The hook receives the manifest
directory and its values take precedence over environment variables.
See [RTL inputs](rtl.md) and [source paths](../rtl/sources-yaml.md#paths-and-include-directories).

## StageRecipe

A stage publishes a result of one component. The typed recipe's `result`
is a [StagePackage](runtime.md#stagepackage) class that supplies `stage` and
`schema_version`. A recipe without a typed result declares both directly,
for example `stage = "scan"` and `schema_version = "1.0"`.

| Declaration | Purpose |
| --- | --- |
| `inputs` | Required slots, each accepting a primary or earlier stage recipe type |
| `primary_stage` | Key in `upstream` for the package with the primary role. Set it to `"rtl"` for an RTL input. The API default is `"primary"`. |
| `component` | Full Conan name of the owning primary |
| `upstream` | Input keys mapped to specific versions, optionally including recipe revisions |
| `requires_packages` | Additional private packages used by this stage |

`input_types()` returns the choices for each input slot. `bind_inputs(upstream)`
validates the chosen keys and returns the corresponding recipe types.
`upstream_refs` holds the resolved recipe coordinates for the declared versions.
Override `package_name(component, stage)` consistently across a flow to change
the default `<component>-<stage>` naming rule.

## one_of

`one_of(*recipes)` groups two or more alternatives into one required slot.
For example, `inputs = (one_of(RtlRecipe, PreparedRecipe),)` requires
the project to choose one of the two in `upstream`. Other slots remain
required. See the [stage example](../advanced/stages.md).
