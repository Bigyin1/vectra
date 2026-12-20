# Recipes

[API reference](README.md) · [Choosing a recipe](../flow-design.md#choose-a-recipe) · [Tool contexts](runtime.md)

Import the recipe base from `vectra.api.recipes`. Define the
flow's reusable types in Python. A project's `conanfile.py` subclasses a
type and supplies the package coordinates and concrete dependencies.

## PackageRecipe

All recipes inherit this base. Use it directly for standalone resources.
Map published names to source paths in `artifacts`. List names that refer
to shared storage in `external_names`. Set `payload` for JSON metadata and
`track_sources` to record Git coordinates for development on any stage.
The [typed result](runtime.md#package) controls what a tool receives.
`lockfile` points to `conan.lock`.

Set `name` and `version` explicitly. Declare `requires` as a reference
or tuple of references. Declare optional `dev_requires` as a tuple.
Use exact `name/version` references, optionally with `#revision`.
Vectra reads host packages published with Vectra metadata. Build requirements,
settings and dynamic requirement methods are outside this API.
The working recipe controls both sets. Exported recipes replay only
the resolved ordinary requirements at their pinned revisions.

```python
from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Artifact, Package, Stage, StageContext


class VectorFiles(Package):
    schema_version = "1.0"
    smoke = Artifact("smoke.hex")


class Vectors(PackageRecipe):
    name = "controller-vectors"
    version = "1.0"
    stage = Stage("vectors", VectorFiles, StageContext)
    artifacts = {"smoke.hex": "vectors/smoke.hex"}
    requires = ("controller/1.0",)
    dev_requires = ("controller-pnr/1.0",)
```

Publish declared files on a typed recipe through `catalog.context(recipe).publish()`.
Use the same context to read dependencies and publish declared files.
For a standalone resource, `recipe.publish(catalog, ...)` opens a fresh
context and accepts files supplied by the caller.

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
Publish all stages through
[StageContext.publish](runtime.md#stagecontext) or [run_stage](runtime.md#run_stage).
The context records the exact inputs used.

## RtlModelsRecipe

Use `vectra_rtl.recipes.RtlModelsRecipe` for a package that contributes
models alongside other artifacts. Declare a stage with its own
`Package` subclass. With `track_sources = False`, publish model files under
`rtl/` or supply `rtl/sources.yaml`. For models in Git set `track_sources = True`
and keep `sources.yaml` alongside the recipe. A technology library is
[one example](../stub-flow.md).

## RtlRecipe

Import `RtlRecipe` from `vectra_rtl.recipes`. It supplies a default
`Stage("rtl", RtlPackage, RtlContext)`. To use a specialized result or context, set
`stage = CustomRTL`.

This recipe tracks Git sources by default. Its RTL-specific `rtl_kind`
defaults to `"soft-ip"`. Use `"hard-macro"` or `"compiled-memory"` for a
macro with one fixed design top.
The RTL classification belongs to the add-on.

Override
`source_variables_hook(self, root)` to return a mapping of variable names
to strings for that package's `sources.yaml`. The hook receives the manifest
directory and its values take precedence over environment variables.
See [RTL inputs](rtl.md) and [source paths](../rtl/sources-yaml.md#paths-and-include-directories).

## Migrating a flow

Replace role-based recipe bases with `PackageRecipe`. Give each package
explicit coordinates, flatten all direct inputs into `requires` and make
tool-only inputs opt-in. Move compatibility rules into the flow context.
Republish changed recipes in dependency order and regenerate `conan.lock`
for each consumer. Old exported recipes that import removed classes
require their original environment.
