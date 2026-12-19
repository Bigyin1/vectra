# Python API reference

[Documentation](../README.md) · [Flow development](../advanced/README.md) · [Class diagrams](../advanced/object-model.md)

Start with the task you want to perform. Each page lists the import path,
the relevant arguments and what the caller gets back.

| Task | Module | Entry points |
| --- | --- | --- |
| Read or fetch a package | `vectra.api.catalog`, `vectra.api.records` | [Catalog, Ref, Record](catalog.md) |
| Use a local checkout or handle failures | `vectra.api.workspace`, `vectra.api.errors` | [Workspace](catalog.md#workspace), [CatalogError](catalog.md#errors) |
| Define a component or stage | `vectra.api.recipes`, `vectra_rtl.recipes` | [PackageRecipe, ComponentRecipe, RtlRecipe, StageRecipe](recipes.md) |
| Run a tool and publish its outputs | `vectra.api.runtime`, `vectra_rtl.context` | [GitSources, Package, RecipeContext, RtlContext, Stage, StageContext, StagePackage, StageResult, run_stage](runtime.md) |
| Select and lock dependency results | `vectra.api.recipes`, `vectra.api.runtime` | [lock_components, result](stages.md) |
| Assemble compiler inputs | `vectra_rtl` | [source_list, testbench_sources, RtlPackage, SourceList](rtl.md) |
| Order packages or check a design | `vectra_rtl.slang` | [sort_packages, run_slang, SlangReport](rtl.md#slang) |
| Configure a run and record timings | `vectra.api.config`, `vectra` | [VectraConfig, get_logger, timed](tools.md) |
| Add commands to a flow | `vectra.tools.cli`, `vectra_rtl.cli` | [Typer helpers](tools.md#cli-registration) |
| Test publication with isolated clients | `vectra.testing` | [environment, local_server](tools.md#testing) |

## From a recipe to a tool

The example reads a working stage recipe and runs a tool defined by the
flow. The project recipe identifies the stage.
The recipe directory needs a matching `conan.lock`.

```python
from pathlib import Path

from vectra.api.catalog import Catalog
from vectra.api.records import Record
from vectra.api.runtime import StageResult, run_stage


def run_local(path: Path) -> StageResult | Record:
    catalog = Catalog()
    recipe = catalog.read_recipe(path)
    return run_stage(catalog, recipe)
```

For the transformation, see the [complete stage example](../advanced/stages.md#define-the-recipe-and-tool).
For a command that needs only RTL inputs, start with [source_list](rtl.md#source_list).
