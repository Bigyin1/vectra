# Tool contexts and results

[API reference](README.md) · [Recipes](recipes.md) · [Catalog](catalog.md)

## Open a tool context

```python
from vectra.api.catalog import Catalog
from vectra_stub_flow.be.packages import NetlistPackage

catalog = Catalog()
recipe = catalog.read_recipe("backend/pnr/conanfile.py")
ctx = catalog.context(recipe)
netlist = ctx.upstream.one(NetlistPackage)
print(netlist.ref, netlist.netlist)
```

Pass `expected=MyContext` to require a specific context class. A working
recipe accepts context options such as `dev=True`. A published `Ref`
opens a read-only context for inspecting the release's dependencies.

## RecipeContext

Working and published contexts expose `catalog`, `ref` and a shared `graph`.
Use `ctx.upstream` for earlier stage results and `ctx.dependencies` for
`requires` plus enabled `dev_requires`. Both support the queries below.
Iteration yields direct package names in the selected group. Reading a
package materializes and caches its contents.

| Query | Meaning |
| --- | --- |
| `deps["backend-scripts"]` | One direct package by name |
| `deps.one(NetlistPackage)` | Exactly one direct match. Missing or ambiguous inputs raise `InvalidPackage` |
| `deps.one(NetlistPackage, name="demo-cpu-synth")` | Require both the name and the exact result class |
| `deps.all(NetlistPackage)` | All direct matches, possibly an empty tuple |
| `deps.topological()` | This group's direct inputs and their transitive dependencies, producers first |
| `deps.is_ancestor(netlist.ref, scan.ref)` | Whether the scan recipe depends on that netlist, directly or transitively |

Set `deps` to either group. A shared transitive dependency can appear
in both topological traversals. `is_ancestor` always checks the whole graph.
Use `ctx.graph.dependencies()` to inspect all direct records together.

Type queries use the exact class declared by
the package's stage. A recipe without a stage supplies a plain `Package`.
Both `all()` and `topological()` batch missing Git checkouts into one Conan
install per query. Repeated queries and subgraphs reuse fetched contents.
Ancestry uses only the resolved graph and excludes the node itself. It
does not inspect tool inputs or compare binary artifacts.

## RtlContext

See [RTL inputs](rtl.md) for target and top selection. A downstream tool
can prepare inputs with `dependency_sources(ctx, rtl, target="synth")`
from `vectra_rtl.context`, using the RTL package selected from its dependencies.

## Stage

`Stage(name, result, context, run=None)` binds a result class and context
to an optional transformation. See [a complete example](../advanced/stages.md).

## StageContext

A working context exposes `recipe`, `recipe_dir`, `lockfile`, `options` and
`dev`. Read `ctx.stage` for recipes declaring a stage. Override
`validate_inputs()` to check package combinations before the tool runs.

```python
from vectra.api.errors import InvalidPackage
from vectra.api.runtime import StageContext
from vectra_stub_flow.be.packages import NetlistPackage
from vectra_stub_flow.dft.packages import ScanTclPackage


class LayoutContext(StageContext):
    def validate_inputs(self) -> None:
        deps = self.upstream
        netlist = deps.one(NetlistPackage)
        for scan in deps.all(ScanTclPackage):
            if not deps.is_ancestor(netlist.ref, scan.ref):
                raise InvalidPackage(f"{scan.ref} does not depend on {netlist.ref}")
```

`ctx.run(directory=None)` prepares a result. Call `ctx.publish(result)` on
the same context. Use `ctx.publish()` for declared files. Development
contexts cannot publish. Publication reuses the context's graph and records
every declared direct requirement, including packages that the tool never
opened. For every recipe, even one without a stage, changing or deleting
`conan.lock` after opening the context stops publication. Open a new context
and repeat the operation with the new inputs.

## Package

A `Package` gives tools typed access to a stage result. The catalog and
publication APIs use [Record](catalog.md#record) for storage metadata.
Use `ctx.upstream` or `ctx.dependencies` to obtain packages.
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

`ref` identifies the resolved package.
`published_schema_version` gives the stored format. `has_output(role)`
checks availability without downloading files. `file(role)` returns a
path. `files` and `payload` expose the published names and JSON metadata.
For generated files, Vectra uses the basename and prefixes it with the role
when basenames collide. A role containing a directory, such as
`Artifact("rtl/register.sv")`, sets the exact package path. Declared recipe
files keep their published names. With no `Artifact` fields, `StageResult`
keys are the published names.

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

Declare a checkout as a field on any result class.

```python
from vectra.api.runtime import GitSources, Package


class Scripts(Package):
    schema_version = "1.0"
    sources = GitSources()
```

Publication records the Git URL and exact commit. No separate recipe flag
is needed. Consumers read the repository root from `scripts.sources`, including for a nested recipe in a workspace.
The Git server must retain that commit. The checkout is fetched when the
typed result is requested through either input group.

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

## run_stage

Import `run_stage` from `vectra.api.runtime.execution`.

`run_stage(catalog, recipe, *, publish=False)` selects the recipe's stage
and returns a local-only `StageResult` in a new directory under `.build`. A shared
storage output can point elsewhere. Local outputs must be regular files. Declare required
files with `Artifact()` and shared files with `Artifact(external=True)`.

With `publish=True`, the transformation runs in a temporary directory.
Vectra validates the outputs and returns a published `Record`. External
paths must be absolute and outside that directory. Publication checks
`conan.lock` against its contents when the context opened. Use `ctx.run()` followed by
`ctx.publish(result)` when the caller provides configuration or runs
additional checks between these steps.
