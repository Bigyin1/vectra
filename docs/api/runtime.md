# Tool contexts and results

[API reference](README.md) · [Recipes](recipes.md) · [Catalog](catalog.md)

## Open a tool context

```python
from vectra.api.catalog import Catalog
from vectra_stub_flow.be.packages import NetlistPackage

catalog = Catalog()
recipe = catalog.read_recipe("backend/pnr/conanfile.py")
execution = catalog.prepare(recipe)
ctx = execution.context
netlist = ctx.build_inputs.one(NetlistPackage)
print(netlist.ref, netlist.netlist)
```

Pass `expected=PnRContext` to check the flow's context type and get an
`Execution[PnRContext]`. Preparation calls `validate_inputs()` once. Typed input declarations trigger resolution and type checks before this hook.
Other recipes resolve the graph on first use.

To inspect a release, use `catalog.context(Ref("demo-cpu-pnr/1.0"))`.
This resolves the reference and returns a base `Context` for the selected
revision. It has no working directory. Reading `recipe_dir` on a release
raises `InvalidPackage`.

## Context

Pass `execution.context` to development tools. The transformation receives
that same object. It exposes `ref`, `options` (resolved Conan options),
`dev` and, for working recipes, `recipe_dir`. The recipe selects a context
subclass through `context_type`.

Use `ctx.dependencies` for runtime inputs, `ctx.build_inputs` for build inputs
and `ctx.dev_inputs` for enabled development inputs. String declarations
keep `upstream` in `ctx.upstream`. Each group supports the queries below.
Iteration yields direct package names in the selected group. Reading a
package materializes and caches its contents.

| Query | Meaning |
| --- | --- |
| `deps["backend-scripts"]` | One direct package by name |
| `deps.one(NetlistPackage)` | Exactly one direct match. Missing or ambiguous inputs raise `InvalidPackage` |
| `deps.one(NetlistPackage, name="demo-cpu-synth")` | Require both the name and the exact result class |
| `deps.all(NetlistPackage)` | All direct matches, possibly an empty tuple |
| `deps.topological()` | This group's direct inputs and their transitive dependencies, producers first |
| `ctx.is_ancestor(a, b)` | Whether `b` depends on `a` in the current Conan graph |
| `ctx.built_from(scan, netlist)` | Whether the published scan result records this netlist as a build input, directly or transitively |

Set `deps` to any group. A shared transitive dependency can appear
in multiple topological traversals. `ctx.is_ancestor` accepts packages or
references and checks the whole graph. For low-level graph inspection
outside a tool, see [Catalog.resolve](catalog.md#catalog).

Type queries match the recipe's exact `result` class. The default is `Package`.
Both `all()` and `topological()` batch missing Git checkouts into one Conan
install per query. Repeated queries and subgraphs reuse fetched contents.
`built_from(result, source)` reads the selected result’s `built_with` metadata
without downloading its build inputs. The history includes direct build inputs
and their build histories, regardless of which files the tool opened. It
excludes runtime and development edges. A source in the current graph must
match both recipe revision and package ID. For a source outside the graph,
pass an exact `Ref("name/version#revision")` to check that revision alone.
An editable or older result without history cannot establish a match.

## RtlContext

See [RTL inputs](rtl.md) for target and top selection. A downstream tool
can prepare inputs with `dependency_sources(ctx, rtl, target="synth")`
from `vectra_rtl.context`, using the RTL package selected from its dependencies.

## Validate inputs

Override `validate_inputs()` to reject incompatible input combinations.

```python
from vectra.api.errors import InvalidPackage
from vectra.api.runtime import Context
from vectra_stub_flow.be.packages import NetlistPackage
from vectra_stub_flow.dft.packages import ScanTclPackage


class LayoutContext(Context):
    def validate_inputs(self) -> None:
        deps = self.build_inputs
        netlist = deps.one(NetlistPackage)
        for scan in deps.all(ScanTclPackage):
            if not self.built_from(scan, netlist):
                raise InvalidPackage(f"{scan.ref} does not depend on {netlist.ref}")
```

## Execution

Use `catalog.prepare(recipe)` to obtain an `Execution`. A typical CLI
can run development checks and then choose whether to publish.

```python
from vectra_stub_flow.be.stages import PnRContext

execution = catalog.prepare(recipe, expected=PnRContext)
lint(execution.context)
result = execution.run()
if publish:
    release = execution.publish(result)
```

| Operation | Behavior |
| --- | --- |
| `run(directory=None)` | Calls `transform(ctx, directory)` and validates the returned `Result`. Defaults to a fresh directory under `.build`. |
| `publish()` | Publishes declared files for a recipe without a transformation. |
| `publish(result)` | Publishes prepared outputs without invoking a tool. A result returned by `run()` belongs to that execution. |
| `run_and_publish()` | Runs in a temporary directory, publishes once and cleans up. External artifacts must live outside that directory. |

Publication returns a `Record` with runtime requirements pinned and build
inputs recorded separately. `dev=True` enables development inputs
and disables publication. Vectra captures `conan.lock` at `prepare()`.
If the lock changes, prepare a new execution. The flow is responsible for
keeping the recipe and other working files consistent through publication.

See [a complete transformation](../advanced/stages.md).

## Package

A `Package` gives tools typed access to a stage result. The catalog and
publication APIs use [Record](catalog.md#record) for storage metadata.
Use a context input group to obtain packages.
A subclass inherits its parent's fields.

```python
from pathlib import Path
from vectra.api.runtime import Artifact, Metadata, Package


class Layout(Package):
    schema_version = "1.1"
    gds = Artifact()
    area = Metadata(float)


result = Layout.create(gds=Path("chip.gds"), area=42.0)
release = execution.publish(result)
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
files keep their published names. With no `Artifact` fields, `Result`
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
report = SynthesisReport(execution.publish(result))
count: int = report.statistics.cells["sequential"]
```

`create()` accepts an instance of the declared model or its JSON data.
Model instances are serialized with field aliases. The serialized data must
validate against the same model. When constructing `Result` directly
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

Any recipe can set `track_sources = True` to record Git coordinates
for development. This alone adds no field to its result. Developers can
open the project with `workspace.open(ref)` or explicitly inspect the raw
record using `catalog.get(ref, with_sources=True)`.

## Result

`Package.create(...)` returns a `Result`. For dynamic file lists, return
`Result(outputs, metadata={}, external_outputs=frozenset())` directly.
`outputs` maps roles or published names to paths. `external_outputs` selects
absolute paths to retain on shared storage. The payload key `outputs` is
reserved for the mapping from artifact roles to published names.

`execution.run()` returns a snapshot with read-only output paths and nested metadata.
JSON arrays become tuples in memory. Keep the files at these paths unchanged
until publication.
