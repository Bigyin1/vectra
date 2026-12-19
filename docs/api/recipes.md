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

- `component_kind` is optional. `requires_packages` lists shared requirements.
- `primary_stage` identifies the stage producing this package. List downstream
  `Stage` objects in `stages` and the selectable handoffs in `final_stages`.
  Primary-only components need no stage declarations.
- `dependency_finals` maps dependency names to the chosen final stage
  object or its name. A single available final is implicit.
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

A typed recipe binds a [Stage](runtime.md#stage) to a project. The flow
sets `component_recipe` to the owning component's recipe class and
`definition` to the stage object. The project supplies these fields.

| Declaration | Purpose |
| --- | --- |
| `component` | Full Conan name of the owning primary |
| `upstream` | Stage objects or names mapped to exact versions, optionally including recipe revisions |
| `requires_packages` | Private packages used by the stage code |

`bind_inputs(upstream)` checks the declared contracts and returns the selected
producers keyed by stage name. Each input must have exactly one supplier.
`upstream_refs` holds the corresponding Conan references. Override
`package_name(component, stage)` on the component recipe to change the default
`<component>-<stage>` naming rule for both publication and selection.

See the [stage example](../advanced/stages.md) for a complete declaration.
