# Python API reference

[Documentation](../README.md) · [Flow development](../advanced/README.md) · [Class diagrams](../advanced/object-model.md)

Start with the task you want to perform. Each page lists the import path,
the relevant arguments and what the caller gets back.

| Task | Module | Entry points |
| --- | --- | --- |
| Read or fetch a package | `vectra.api.catalog`, `vectra.api.records` | [Catalog, Ref, Record](catalog.md) |
| Use a local checkout or handle failures | `vectra.api.workspace`, `vectra.api.errors` | [Workspace](catalog.md#workspace), [CatalogError](catalog.md#errors) |
| Define a component or stage | `vectra.api.recipes` | [PackageRecipe, ComponentRecipe, RtlRecipe, StageRecipe, one_of](recipes.md) |
| Run a tool and publish its outputs | `vectra.api.runtime` | [RecipeContext, RtlContext, StageContext, StagePackage, run_stage](runtime.md) |
| Choose compatible stage results | `vectra.api.stages` | [ComponentStages, StagePlan, StagePins, LockedStages, StageLock](stages.md) |
| Assemble compiler inputs | `vectra.api.rtl` | [source_list, testbench_sources, RtlPackage, SourceList](rtl.md) |
| Order packages or check a design | `vectra.api.slang` | [sort_packages, run_slang, SlangReport](rtl.md#slang) |
| Configure a run and record timings | `vectra.api.config`, `vectra` | [VectraConfig, get_logger, timed](tools.md) |
| Add commands to a flow | `vectra.tools.cli` | [Typer helpers](tools.md#cli-registration) |
| Test publication with isolated clients | `vectra.testing` | [environment, local_server](tools.md#testing) |

## From a recipe to a tool

The example reads a working stage recipe and runs a tool defined by the
flow. The caller supplies the stage class and the path to its `conanfile.py`.
The recipe directory needs a matching `conan.lock`.

```python
from pathlib import Path

from vectra.api.catalog import Catalog
from vectra.api.records import Record
from vectra.api.runtime import OutputKind, StageContext, run_stage


def run_local(path: Path, tool: type[StageContext]) -> dict[OutputKind, Path] | Record:
    catalog = Catalog()
    recipe = catalog.read_recipe(path)
    return run_stage(catalog, recipe, tool)
```

For the tool implementation, see the [complete stage example](../advanced/stages.md#define-the-recipe-and-tool).
For a command that needs only RTL inputs, start with [source_list](rtl.md#source_list).
