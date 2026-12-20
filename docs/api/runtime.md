# Tool contexts and results

[API reference](README.md) · [Recipes](recipes.md) · [Stage example](../advanced/stages.md)

## Open a tool context

Use `catalog.context(recipe)` once per tool invocation. The recipe selects
the flow's context class. Opening a context prepares inputs without running
the transformation or publishing anything. A recipe uses its component’s primary
stage unless it explicitly selects another stage.

```python
from vectra.api.catalog import Catalog
from vectra.api.runtime import StageContext
from vectra_stub_flow import HardMacro

catalog = Catalog()
recipe = catalog.read_recipe("soc/backend/pnr/conanfile.py")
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
| Working `RtlRecipe` | `RtlContext` or the flow's subclass |
| Working `StageRecipe` | The stage's declared `StageContext` subclass or `StageContext` itself |
| Published primary `Ref` | `RecipeContext` for inspecting that release's dependencies |

## RecipeContext

Import `RecipeContext` from `vectra.api.runtime.context` for type annotations.
All contexts expose `catalog`, `primary_ref`, `graph` and `components`.
`primary_ref` always identifies the owning component. Working stages also
expose `ctx.recipe`. Use `ctx.graph` to share Conan resolution and fetched
files across tool queries. The read-only `components` mapping uses Conan
package names and includes transitive dependencies.

- `ctx.components.direct` lists the immediate components. Each node exposes
  `ref`, `primary_stage`, `final_stage` and direct `dependencies`.
- `ctx.components.topological()` returns dependencies before consumers once each.
  With `stop_at=lambda node: node.final_stage is HardMacro.PnR`, PnR components
  are included but their outgoing edges are skipped. A shared node remains
  visible if another path reaches it.
- `cpu = ctx.components["demo-cpu"]` selects a component without fetching files.
- `cpu.result()` reads its final result. Pass `HardMacro.RTL` for the typed
  primary, or [`HardMacro.Synthesis`](stages.md#read-a-stage-result) for
  the netlist from the selected history.
- `cpu.selected_stages` lists the selected stage names, including the primary,
  without downloading artifacts.

For low-level access to the primary record without a source checkout, use
`ctx.graph.artifact(cpu.ref)`.

Repeated queries share the selection and fetched results for this
invocation. A downstream context also honors the selections of its own
upstream stages.

## RtlContext

Import `RtlContext` from `vectra_rtl.context`. For a working RTL recipe, use
`catalog.context(recipe, expected=RtlContext, build_context=options, config=settings)`.
Omitting the two settings uses `BuildContext()` and `VectraConfig()`.

| Call | Returns |
| --- | --- |
| `sources(module=None, *, target, exclude_macros=False)` | One [SourceList](rtl.md#sourcelist). Pass `target=None` for the default. |
| `publish()` | Publish an identity stage. For generated RTL, supply the prepared result. |

For [simulation](rtl.md#simulation), use `sources(target="sim")` and iterate over
the returned `tops`.

## Stage

`Stage(name, result, context, run=None)` describes a producer. Its recipe
selects direct predecessors in `upstream`. Every stage, including an identity
primary, declares a `Package` subclass with a `schema_version`. A package
that only needs named files can use the inherited `files` mapping.

The type checker infers `Stage[ResultT, ContextT]` from `result` and `context`.
For example, the stub flow's `HardMacro.Synthesis` has type
`Stage[NetlistPackage, SynthesisContext]`. The transformation must accept
that context and a `Path`, and return `StageResult`. Pass the stage
object to preserve that type when reading a package. If a helper accepts
a stage, keep its result type in the annotation, e.g. `Stage[NetlistPackage]`.
An unparameterized `Stage` loses that detail.

Vectra checks the exact result class on typed lookup and the schema major
when wrapping a published package. Override `StageContext.validate_inputs()`
to check the combination of predecessors before a tool runs. For example,
the stub PnR stage requires synthesis and accepts an optional Scan Tcl input.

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

Publish the result of `ctx.run()` through the same context. Each run captures
the dependency results requested during preparation and execution, including
cache hits. Later diagnostics cannot add inputs to that result. A new attempt
starts with a fresh record of reads, even after a failure.

A tool may also prepare its own `StageResult` and pass it to `ctx.publish(result)`.
In that case publication uses the reads currently recorded by the context.
Publication never runs a tool.

A tool can inspect `ctx` without calling either method. Flow-specific settings
such as `threads` belong to this invocation. Conan resolves the package options.

| Member | Scope |
| --- | --- |
| `stage`, `recipe`, `recipe_dir` | Selected stage, working recipe and directory containing its `conanfile.py` |
| `ref`, `options` | Current stage coordinates and its resolved Conan options |
| `is_primary` | Whether the stage owns the component. Its `upstream` is then empty. |
| `primary_ref`, `lockfile` | Owning release and the stage recipe's Conan lock |
| `upstream[HardMacro.Synthesis]` | Direct predecessor with the declared `NetlistPackage` type |
| `upstream.get(HardMacro.ScanTcl)` | Optional direct predecessor. Returns the typed package or the supplied default (implicitly `None`). |
| `HardMacro.ScanTcl in ctx.upstream` | Check whether this direct predecessor is present. |
| `upstream["synth"]` | Direct predecessor by name. Its static type is `Package`. |
| `private.direct`, `private.topological()` | Direct private records or all reachable private records in dependency order. Publication records only direct requirements. |
| `private["backend-scripts"]` | Private package record keyed by Conan name. For a primary this includes standalone resources. Component dependencies are available through `components`. |
| `components` | Dependencies of the owning primary, as in [RecipeContext](#recipecontext) |
| `run(directory=None)` | Run and validate a transformation in the given directory or a fresh directory under `.build`. |
| `publish(result)` | Publish prepared files and metadata, preserving the input selections and checking the original lock. |
| `publish()` | Publish declared artifacts and payload for a stage without a transformation. |
| `input_metadata()` | Optional flow-defined description for input inspection, empty by default |

Indexing, membership and `get()` accept a stage object or its name.
A stage object also checks the result type. A mismatch raises `InvalidPackage`
even for optional inputs. Iteration yields stage names.

For a direct RTL input, call `vectra_rtl.context.primary_sources(ctx, target="synth")`
to reuse this graph.

## Package

A `Package` gives tools typed access to a stage result. The catalog and
publication APIs use [Record](catalog.md#record) for storage metadata.
Both `ctx.upstream` and `ctx.components[name].result()` return packages.
A subclass inherits its parent's fields.

```python
from pathlib import Path
from vectra.api.runtime import Artifact, Metadata, Package


class Layout(Package):
    schema_version = "1.1"
    gds = Artifact()
    area = Metadata(float)


result = Layout.create(gds=Path("chip.gds"), area=42.0)
release = ctx.publish(result)
layout = Layout(release)
gds: Path = layout.gds
area: float = layout.area
```

`Artifact()` uses the field name as its role. Set an alias with
`Artifact("routed-netlist")` or use `external=True` for an absolute path
on shared storage. `Metadata` accepts `str`, `int`, `bool`, `float` and Pydantic
`BaseModel` subclasses. Scalar fields require the exact declared type.
`create()` checks keyword names and values at runtime. Local execution
and publication validate required files and metadata. Reading a compatible
older minor checks each field on access. See [version rules](../advanced/stages.md#version-a-result).

`ref` and `primary_ref` identify the package and its owning release.
`published_schema_version` gives the stored format. `has_output(role)`
checks availability without downloading files. `file(role)` returns a
path. `files` and `payload` expose the published names and JSON metadata.
For a result using file names directly, list mandatory paths in
`required_outputs` and read each with `file(name)`.

### Nested metadata

Declare a Pydantic model for a field that contains structured data.

```python
from pydantic import BaseModel
from vectra.api.runtime import Metadata, Package


class Statistics(BaseModel):
    area: float
    cells: dict[str, int]


class SynthesisReport(Package):
    schema_version = "1.0"
    statistics = Metadata(Statistics)


stats = Statistics(area=42.0, cells={"sequential": 300})
result = SynthesisReport.create(statistics=stats)
report = SynthesisReport(ctx.publish(result))
count: int = report.statistics.cells["sequential"]
```

`create()` accepts an instance of the declared model or its JSON data.
Model instances are serialized with field aliases. The serialized data must
validate against the same model. When constructing `StageResult` directly
or setting a recipe's `payload`, supply JSON data.

The stored payload contains JSON. Reading `report.statistics` validates
that field and returns a fresh `Statistics` instance. Changes to the instance
do not modify the package. A validation failure raises `InvalidPackage`
with the field name and Pydantic's diagnostic.

## GitSources

Declare a checkout as a field on any primary or downstream result class.

```python
from vectra.api.runtime import GitSources, Package


class Scripts(Package):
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

## StageResult

`Package.create(...)` returns a `StageResult`. For dynamic file lists, return
`StageResult(outputs, metadata={}, external_outputs=frozenset())` directly.
`outputs` maps roles or published names to paths. `external_outputs` selects
absolute paths to retain on shared storage. The payload key `outputs` is
reserved for the mapping from artifact roles to published names.

`ctx.run()` returns a snapshot with read-only output paths and nested metadata.
JSON arrays become tuples in memory. Keep the files at these paths unchanged
until publication.

## Local results in a workspace

Create the producer's `conan.lock` with the flow's [lock command](../cli.md#recipe-commands)
before the first default run, even for a generated primary with no dependencies.
Vectra reuses the context's Conan graph or resolves it once to obtain the
producer's package ID and layout. Each configuration has its own directory
beside the recipe by default.

```text
.build/<package_id>/
  result.json
  runs/<unique-run>/
```

If you customize the Conan layout, call `super().layout()` and keep
`self.folders.build` distinct for each package ID.

A successful `ctx.run()` or `run_stage(catalog, recipe)` atomically replaces
`result.json` for that configuration. It stores the same package metadata as
publication, including the selected component results, and relative paths to
local outputs. External artifacts keep their absolute paths. Switching back
to a previous package ID reuses its last successful run. Keep the output
directories in place and ignore `.build/` in Git.

Failed runs, explicit `ctx.run(directory)` calls and
`run_stage(..., publish=True)` leave the selection unchanged.

Register the producer with [Workspace](catalog.md#workspace) and create a
fresh consumer context. The same typed access, such as
`ctx.upstream[DftInsertion].rtl`, now points to the local file. Existing
contexts retain their original inputs. Source-only stages keep reading
their checkout directly. A recipe can also supply explicit `artifacts` when
there is no saved run.

Vectra checks the producer reference, stage, schema version and package ID.
The producer's ID excludes its dependencies, so Vectra also compares the
resolved references and package IDs of direct inputs. It checks metadata and
local files without requiring shared storage to be mounted. Rerun the stage
if an input changed or a file disappeared.

**Run affected stages explicitly after editing inputs.** Source contents,
scripts and changes to artifacts under the same reference are not tracked
for freshness. Vectra never triggers upstream builds. Publication requires
a graph without editable inputs.

See the [DFT to synthesis example](../advanced/stub-run.md#use-local-dft-output-in-synthesis).

## run_stage

Import `run_stage` from `vectra.api.runtime.execution`.

`run_stage(catalog, recipe, *, publish=False)` selects the recipe's stage
and returns a local-only `StageResult` in a new directory under `.build`. A shared
storage output can point elsewhere. For both primary and downstream
transformations, local outputs must be regular files. Declare required
roles in `required_outputs` and absolute shared paths in `external_outputs`
on the result class.

With `publish=True`, either stage role runs in a temporary directory.
Vectra validates the outputs and returns a published `Record`. External
paths must be absolute and outside that directory. Publication checks
`conan.lock` against its contents when the context opened. For a primary,
creating, changing or removing `components.lock` also stops publication. Use `ctx.run()` followed by
`ctx.publish(result)` when the caller provides configuration or runs
additional checks between these steps.
