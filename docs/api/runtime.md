# Tool contexts and results

[API reference](README.md) · [Recipes](recipes.md) · [Stage example](../advanced/stages.md)

## Open a tool context

Use `catalog.context(recipe)` once per tool invocation. The recipe selects
the flow's context class. Opening a context prepares inputs without running
the transformation or publishing anything. Every stage recipe uses `definition`.
Inheriting from `ComponentRecipe` marks the primary role.

```python
from vectra.api.catalog import Catalog
from vectra.api.runtime import StageContext
from vectra_stub_flow import HardMacro

catalog = Catalog()
recipe = catalog.read_recipe("soc/backend/pnr-with-scan/conanfile.py")
ctx = catalog.context(recipe, expected=StageContext)

soc_netlist = ctx.upstream[HardMacro.Synthesis].netlist
cpu_netlist = ctx.components["demo-cpu"].result(HardMacro.Synthesis).netlist
scripts = ctx.private["backend-scripts"].files
```

The optional `expected` argument checks the selected class before Vectra
resolves the input graph. It accepts subclasses. A tool can pass its own
context type to get typed access to flow-specific methods.

| Input to `catalog.context` | Context |
| --- | --- |
| Working `ComponentRecipe` | The declared context, with `StageContext` as the default for an identity stage |
| Working `RtlRecipe` | `RtlContext` or the flow's subclass |
| Working `StageRecipe` | The stage's declared `StageContext` subclass or `StageContext` itself |
| Published primary `Ref` | `RecipeContext` for inspecting that release's dependencies |

## RecipeContext

All contexts expose `catalog`, `primary`, `graph` and `components`. Use
`ctx.graph` to share Conan resolution and fetched files across tool queries. The primary is the
working component recipe or a reference to its release. The read-only
`components` mapping uses Conan package names. It includes direct component
dependencies. An RTL primary also exposes macros reached through soft IP
up to each macro boundary.

- `cpu = ctx.components["demo-cpu"]` selects a component. Reading `cpu.ref`
  or listing component names needs no stage artifacts.
- `cpu.primary` fetches the primary package's artifact record without
  requesting a source checkout.
- `cpu.result(HardMacro.RTL)` returns a typed primary with its declared
  source checkout policy.
- [`cpu.result(HardMacro.Synthesis)`](stages.md#read-a-named-result) returns
  a `NetlistPackage` from the selected history. Pass the stage object for
  intermediate results. String lookup is limited to the primary and requests
  declared in `component_results`.
- `ctx.components.all(PackageType, *others)` considers only explicit requests
  and primary packages in component order. A matching request takes precedence
  over the primary. No matches give an empty tuple. An unavailable matching
  result raises an error. Multiple matching requests for one
  component require a named stage. For example, a tool can request
  `ctx.components.all(PhysicalLayout)` across memories and PnR results.

Named and typed lookups share the selection and fetched results for this
invocation. A downstream context also honors the selections of its own
upstream stages.

## RtlContext

Import `RtlContext` from `vectra_rtl.context`. For a working RTL recipe, use
`catalog.context(recipe, expected=RtlContext, build_context=options, config=settings)`.
Omitting the two settings uses `BuildContext()` and `RtlConfig()`.

| Call | Returns |
| --- | --- |
| `sources(module=None, *, target, exclude_macros=False)` | One [SourceList](rtl.md#sourcelist). Pass `target=None` for the default. |
| `testbench_sources(module=None, *, target="sim")` | A mapping from local testbench top to inputs for that top |
| `publish()` | The published primary `Record`. The flow schedules its checks separately. |

## Stage

`Stage(name, result, context, inputs=(), run=None, check_input=None)` describes
a producer. Each input is a class or an abstract interface. A project
chooses one upstream stage per input in its recipe. Subclasses satisfy
the same contract. Both roles can produce a `Package` with named files or a
`StagePackage` with named artifact roles. An untyped primary may return
a raw `Record`. Only downstream stages declare predecessors in `inputs`.

The type checker infers `Stage[ResultT, ContextT]` from `result` and `context`.
For example, the stub flow's `HardMacro.Synthesis` has type
`Stage[NetlistPackage, SynthesisContext]`. The transformation must accept
that context and a `Path`, and return `StageResult`. Pass the stage
object to preserve that type when reading a package. If a helper accepts
a stage, keep its result type in the annotation, e.g. `Stage[NetlistPackage]`.
An unparameterized `Stage` loses that detail.

Vectra looks up the stage by name and checks that its result is an instance
of the declared type or a subclass. An incompatible stage with the same name
raises `InvalidPackage`. Explicit stage lookups also check the requested
reader's schema major, including when a cached result is a subclass.
The same major check applies to `upstream.one(T)` and `components.all(T)`
when T is a versioned package class. Shared interfaces use the concrete producer's schema.

- [`run_stage(catalog, recipe)`](#run_stage) runs and validates the transformation.
- `check_input(package)` optionally checks each direct input, including a primary, when the
  tool context is created. Raise `Conflict` for an unsuitable input and
  `InvalidPackage` for malformed data.

## StageContext

Use the same context for development commands, transformation and publication.
For example, a flow can pass its own configuration to any working stage.

```python
from dataclasses import dataclass
from vectra.api.runtime import StageContext


@dataclass(frozen=True)
class ToolContext(StageContext):
    threads: int = 4


# The recipe's Stage declares context=ToolContext.
ctx = catalog.context(recipe, expected=ToolContext, threads=8)
result = ctx.run()
release = ctx.publish(result)
```

A tool can inspect `ctx` without calling either method. Flow-specific settings
such as `threads` belong to this invocation. Conan resolves the package options.

| Member | Scope |
| --- | --- |
| `recipe`, `recipe_dir` | Working recipe and directory containing its `conanfile.py` |
| `ref`, `options` | Current stage coordinates and its resolved Conan options |
| `is_primary` | Whether the stage owns the component. Its `upstream` is then empty. |
| `primary_ref`, `lockfile` | Owning release and the stage recipe's Conan lock |
| `upstream[HardMacro.Synthesis]` | Direct predecessor with the declared `NetlistPackage` type |
| `upstream["synth"]` | Direct predecessor by name. Its static type is `Record | Package`. |
| `upstream.one(PackageType)` | Exactly one predecessor matching the type or contract. Raises `InvalidPackage` on zero or multiple matches. |
| `private["backend-scripts"]` | Private package record keyed by Conan name. For a primary this includes standalone resources. Component dependencies are available through `components`. |
| `components` | Dependencies of the owning primary, as in [RecipeContext](#recipecontext) |
| `run(directory=None)` | Run and validate a transformation in the given directory or a fresh directory under `.build`. |
| `publish(result)` | Publish prepared files and metadata, preserving the input selections and checking the original lock. |
| `publish()` | Publish the recipe's declared artifacts and payload directly. Neither publication call runs the transformation. |
| `input_metadata()` | Optional flow-defined description for input inspection, empty by default |

For a direct RTL input, call `vectra_rtl.context.primary_sources(ctx, target="synth")`
to reuse this graph.

## Package

Subclass `vectra.api.runtime.Package` for a result keyed by published file names. Declare
`schema_version`. Use `ref`, `payload`, `files` and `file(name)` to read the
published result. The [version rules](../advanced/stages.md#version-a-result)
also apply to downstream results.

## GitSources

Declare a checkout as a field on any primary or downstream result class.

```python
from vectra.api.runtime import GitSources, StagePackage


class Scripts(StagePackage):
    schema_version = "1.0"
    sources = GitSources()
```

Publication records the Git URL and exact commit. No separate recipe flag
is needed. Consumers read the repository root from `scripts.sources`, including for a nested recipe in a workspace.
The Git server must retain that commit. The checkout is fetched when the
typed result is requested through `upstream` or `components`. Creating
`components.lock` only reads metadata and checks binary availability.

`GitSources(optional=True)` exposes a checkout when one is tracked and
returns `None` otherwise. The RTL add-on uses this form for `rtl.source`
because a project can also supply generated files in its package.
`rtl.sources(...)` builds the compiler inputs.

Any stage recipe can set `track_sources = True` to record Git coordinates
for development. This alone adds no field to its result. Developers can
open the stage with `workspace.open(ref)` or explicitly inspect the raw
record using `catalog.get(ref, with_sources=True)`.

## StagePackage

Use non-empty strings for output roles. The flow may define its own string constants. Set
`schema_version` and `required_outputs` on the wrapper. Add roles to `external_outputs`
when publication should retain absolute paths on shared storage. The stage definition owns the stage key.

```python
from pathlib import Path

from vectra.api.runtime import StagePackage


class Layout(StagePackage):
    schema_version = "1.0"
    required_outputs = frozenset({"gds"})

    @property
    def gds(self) -> Path:
        return self.file("gds")
```

`Layout(record)` checks the primary reference and
[format compatibility](../advanced/stages.md#version-a-result).
`published_schema_version` is the producer's version. `schema_version` is
the wrapper's expected format. Their major versions must match. A concrete
subclass adds roles by declaring only its additional `required_outputs`.
Required roles, external roles and required metadata accumulate across base classes.
For example, `required_metadata = {"pages": int}` requires an integer in the
producer's metadata. A missing field or wrong type fails local execution and
publication. Reads of compatible older results still check individual fields
when the tool asks for them.

`has_output(kind)` checks the published role and file name using metadata
alone. `file(kind)` returns the local or shared path and raises `InvalidPackage`
if the requested output is unavailable. `files` exposes paths by published name.
`ref` and `primary_ref` identify the result and its owning release.

## StageResult

Return `StageResult(outputs, metadata={})` from the transformation. Map
role names to paths in `outputs`. Additional JSON fields such as
`pages` are stored beside the reserved `outputs` key in the
published payload. Typed wrappers expose that mapping as `metadata`.

## run_stage

`run_stage(catalog, recipe, *, publish=False)` selects the recipe's stage
and returns a `StageResult` in a new directory under `.build`. A shared
storage output can point elsewhere. For both primary and downstream
transformations, local outputs must be regular files. Declare required
roles in `required_outputs` and absolute shared paths in `external_outputs`
on the result class.

With `publish=True`, either stage role runs in a temporary directory.
Vectra validates the outputs and returns a published `Record`. External
paths must be absolute and outside that directory. A change to `conan.lock`
during execution stops publication. Use `ctx.run()` followed by
`ctx.publish(result)` when the caller provides configuration or runs
additional checks between these steps.
