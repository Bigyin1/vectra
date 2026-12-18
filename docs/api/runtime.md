# Tool contexts and results

[API reference](README.md) · [Recipes](recipes.md) · [Stage example](../advanced/stages.md)

Import these classes and functions from `vectra.api.runtime`. Use one
context per tool invocation so repeated lookups share a graph and fetched
artifacts.

## RecipeContext

`RecipeContext(catalog, primary)` takes a working `ComponentRecipe` or a
published primary `Ref`. The primary role identifies the owner of the
component release. It places no requirement on the name of the first stage.

- `dependencies(package_type, *others)` returns a tuple of matching typed
  packages in component order. Pass `RtlPackage`, a specialized RTL wrapper
  or a `StagePackage` subclass. No matches give an empty tuple. An unavailable
  result of a matching component raises an error.
- `stage_plan` describes dependencies that declare a final stage.
  `selected_stages` records the choices made so far. `inherited_stages`
  contains choices carried by earlier results, if any.
- A generic primary exposes its direct component dependencies. An RTL
  primary also exposes macros reached through soft IP up to each macro boundary.

## RtlContext

`RtlContext(catalog, primary, build_context=BuildContext(), config=VectraConfig())`
takes a working `RtlRecipe` and adds three operations.

| Call | Returns |
| --- | --- |
| `sources(module=None, *, target, exclude_macros=False)` | One [SourceList](rtl.md#sourcelist). Pass `target=None` for the default. |
| `testbench_sources(module=None, *, target="sim")` | A mapping from local testbench top to inputs for that top |
| `publish()` | The published primary `Record`. The flow schedules its checks separately. |

## StageContext

Subclass `StageContext` and assign a `StageRecipe` class to `recipe`.
Implement `run(self, directory)` to return a mapping from `OutputKind` to
`Path`. Use `MyStage.from_recipe(catalog, recipe)` to inspect inputs before
running a tool. This validates the declared upstream types and their common
primary release.

| Member | Scope |
| --- | --- |
| `primary_ref`, `lockfile` | Owning release and the stage recipe's Conan lock |
| `upstream` | Direct predecessors keyed by the flow's input names |
| `upstream_package(package_type)` | Exactly one matching predecessor. Raises `InvalidPackage` on zero or multiple matches. |
| `primary_sources(*, target, exclude_macros=False)` | Prepared RTL inputs when the stage has a direct `RtlPackage` predecessor |
| `stage_dependencies` | Private package records, such as placement scripts |
| `dependencies(...)` | Other components declared through the owning primary |
| `input_metadata()` | Optional flow-defined description for input inspection, empty by default |
| `execute(directory)` | Calls `run` in a supplied directory and validates the returned output paths |

## StagePackage

Define output roles with a string enum derived from `OutputKind`. Set
`stage`, `schema_version` and `required_outputs` on the wrapper. Add roles to `external_outputs`
when publication should retain absolute paths on shared storage. A matching
typed recipe takes its stage key from this wrapper.

```python
from pathlib import Path

from vectra.api.runtime import OutputKind, StagePackage


class LayoutFile(OutputKind):
    GDS = "gds"


class Layout(StagePackage):
    stage = "pnr"
    schema_version = "1.0"
    required_outputs = frozenset({LayoutFile.GDS})

    @property
    def gds(self) -> Path:
        return self.file(LayoutFile.GDS)
```

`Layout(record)` checks stage identity, primary reference and
[format compatibility](../advanced/stages.md#version-a-result).
`published_schema_version` is the producer's version. `schema_version` is
the wrapper's expected format. Their major versions must match.

`has_output(kind)` checks the published role and file name using metadata
alone. `file(kind)` returns the local or shared path and raises `InvalidPackage`
if the requested output is unavailable. `files` exposes paths by published name.
`ref`, `primary_ref` and `selected_stages` describe the result's provenance.

## run_stage

`run_stage(catalog, recipe, stage, *, publish=False)` takes a loaded project
recipe and a stage **class**. The default returns a dictionary of output roles
and paths in a new directory under `.build`. A shared-storage output can
point elsewhere.

With `publish=True`, Vectra runs in a temporary directory, validates the
outputs and returns a published `Record`. External paths must be absolute
and outside that directory. A change to `conan.lock` during execution
stops publication. See [running a tool locally](README.md#from-a-recipe-to-a-tool).
