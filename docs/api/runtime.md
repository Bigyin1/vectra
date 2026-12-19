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
  result of a matching component raises an error. For stage packages,
  Vectra prefers a matching explicit request, then looks at its published
  predecessors. If several results match, select one by name through
  [StagePins.result](stages.md#stagepins).
- `stage_plan` covers the dependencies listed in `component_results`.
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

## Stage

`Stage(name, result, context, inputs=(), run=None, check_input=None)` describes
a producer. Each input is a class or an abstract interface. A project
chooses one upstream stage per input in its recipe. Subclasses satisfy
the same contract. The primary stage can use `Record` or an RTL wrapper
as its result. Downstream stages produce `StagePackage` subclasses.

- `stage.create_context(catalog, recipe)` resolves the selected inputs and
  validates the recipe. A flow can give this context to any development tool.
- `stage.execute(context, directory)` calls the transformation and validates
  its output files against the declared result type.
- `stage.wrap(record)` checks producer identity and constructs the concrete
  downstream result. A request for a base class retains this concrete type.
- `check_input(package)` optionally checks each downstream input's metadata.
  It can run during partial lock selection, where files are unavailable.
  Raise `Conflict` for an unsuitable input and `InvalidPackage` for malformed data.

## StageContext

Use a subclass when tools need flow-specific accessors. The transformation
and development commands can share the same context.

| Member | Scope |
| --- | --- |
| `primary_ref`, `lockfile` | Owning release and the stage recipe's Conan lock |
| `upstream` | Direct predecessors keyed by the flow's input names |
| `input(package_type)` | Exactly one matching predecessor. Raises `InvalidPackage` on zero or multiple matches. |
| `primary_sources(*, target, exclude_macros=False)` | Prepared RTL inputs when the stage has a direct `RtlPackage` predecessor |
| `stage_dependencies` | Private package records, such as placement scripts |
| `dependencies(...)` | Other components declared through the owning primary |
| `input_metadata()` | Optional flow-defined description for input inspection, empty by default |

## StagePackage

Define output roles with a string enum derived from `OutputKind`. Set
`schema_version` and `required_outputs` on the wrapper. Add roles to `external_outputs`
when publication should retain absolute paths on shared storage. The stage definition owns the stage key.

```python
from pathlib import Path

from vectra.api.runtime import OutputKind, StagePackage


class LayoutFile(OutputKind):
    GDS = "gds"


class Layout(StagePackage):
    schema_version = "1.0"
    required_outputs = frozenset({LayoutFile.GDS})

    @property
    def gds(self) -> Path:
        return self.file(LayoutFile.GDS)
```

`Layout(record)` checks the primary reference and
[format compatibility](../advanced/stages.md#version-a-result).
`published_schema_version` is the producer's version. `schema_version` is
the wrapper's expected format. Their major versions must match. A concrete
subclass can add required roles with `Base.required_outputs | {new_role}`.
The concrete class version applies to the whole package, including inherited roles.

`has_output(kind)` checks the published role and file name using metadata
alone. `file(kind)` returns the local or shared path and raises `InvalidPackage`
if the requested output is unavailable. `files` exposes paths by published name.
`ref`, `primary_ref` and `selected_stages` describe the result's provenance.

## StageResult

Return `StageResult(outputs, metadata={})` from the transformation. Map
`OutputKind` roles to paths in `outputs`. Additional JSON fields such as
`requires_scan_tcl` are stored beside the reserved `outputs` key in the
published payload. Typed wrappers expose that mapping as `metadata`.

## run_stage

`run_stage(catalog, recipe, *, publish=False)` selects the recipe's stage
and returns a `StageResult` in a new directory under `.build`. A shared
storage output can point elsewhere.

With `publish=True`, a downstream stage runs in a temporary directory.
Vectra validates the outputs and returns a published `Record`. External
paths must be absolute and outside that directory. A change to `conan.lock`
during execution stops publication. For a generated primary, run the
transformation locally first and [publish the prepared files](../advanced/stages.md#generated-rtl).
