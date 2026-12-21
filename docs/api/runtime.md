# Tool contexts and results

[API reference](README.md) · [Recipes](recipes.md) · [Catalog](catalog.md)

## Open a tool context

```python
from vectra.api.catalog import Catalog
from vectra_physical import Netlist

catalog = Catalog()
recipe = catalog.read_recipe("backend/pnr/conanfile.py")
execution = catalog.prepare(recipe)
ctx = execution.context
netlist = ctx.build_inputs.one(Netlist)
print(netlist.ref, netlist.netlist)
```

Pass `expected=PnRContext` to check the flow's context type and get an
`Execution[PnRContext]`. Preparation calls `validate_inputs()` once. Typed input declarations trigger resolution and type checks before this hook.
Other recipes resolve the graph on first use.

To inspect a release, use `catalog.context(Ref("demo-cpu--pnr/1.0"))`.
This resolves the reference and returns a base `Context` for the selected
revision. It has no working directory. Reading `recipe_dir` on a release
raises `InvalidPackage`.

## Context

Pass `execution.context` to development tools. The transformation receives
that same object. It exposes `ref`, `options` (resolved Conan options),
`dev` and, for working recipes, `recipe_dir`. The recipe selects a context
subclass through `context_type`.

Use `ctx.dependencies` for runtime inputs, `ctx.build_inputs` for build inputs
and `ctx.dev_inputs` for enabled development inputs. Each group supports the queries below.
Iteration yields direct package names in the selected group. Indexing,
`one()` and `all()` return readers immediately. Inspecting `ref`, `payload`,
`package_id`, `options`, `is_editable`, `file_names` or `has_output()` does
not fetch archives. Reading `files`, an artifact or a Git checkout loads
the contents. All queries are lazy by default. A grouped query can fetch
the selected packages together on first file access. Use `prefetch=True`
on `direct()` or `topological()` for immediate batch loading, or
`metadata_only=True` to prevent downloads even on access. The two flags
are mutually exclusive.

| Query | Meaning |
| --- | --- |
| `deps["backend-scripts"]` | One direct package by name |
| `deps.one(Netlist)` | Exactly one direct match. Missing or ambiguous inputs raise `InvalidPackage` |
| `deps.one(Netlist, name="demo-cpu--synth")` | Require the name and a compatible result format |
| `deps.all(Netlist)` | All direct matches, possibly an empty tuple |
| `deps.group("design")` | Restrict direct roots to inputs declared with this local purpose |
| `deps.graph()` | Inspect the selected runtime edges and dependency order |
| `deps.direct()` | All immediate inputs in the group's iteration order |
| `deps.direct(metadata_only=True)` | Inspect only immediate inputs without downloading their files |
| `deps.topological()` | This group's direct inputs and their transitive dependencies, producers first |
| `deps.topological(select=predicate)` | Return matching packages and continue through all reachable inputs |
| `deps.topological(stop_at=predicate)` | Stop at each matching package. Include it if selected |
| `deps.topological(metadata_only=True)` | Return metadata without fetching archives or Git sources |
| `deps.topological(interface=PhysicalModel)` | Select matching contracts in dependency order |
| `deps.subgraph(package)` | Query the runtime inputs of one direct package in this group |
| `ctx.built_from(scan, netlist)` | Whether the published scan result records this netlist as a build input, directly or transitively |

Use `direct()` to inspect one level. Both `direct()` and `topological()` return
`tuple[Package, ...]` by default. Pass `interface=T` to get `tuple[T, ...]` for matches.
For example, a PnR tool can list its inputs and then fetch the netlist it needs.

```python
for package in ctx.build_inputs.direct(metadata_only=True):
    print(package.ref, package.file_names)

netlist = ctx.build_inputs.one(Netlist)
print(netlist.netlist)
```

With `metadata_only=True`, `package.files` is empty even after an earlier
download. Reading the graph may still fetch Conan recipes. A flow's
`validate_inputs()` can also request files during preparation.

Both `topological()` and `graph()` follow runtime edges from the selected roots
and accept `stop_at`. Shared inputs appear once per query, even if several paths reach
them. Stopping one path leaves other paths open. The root package itself
is excluded. See
[graph access for extensions](catalog.md#graph-access-for-extensions).

Type queries match all requested interface IDs. Use `Package` for any package.
Plain Conan archives without Vectra metadata expose paths relative to the
package directory. Their file list becomes available after fetching the archive.
This path supports published archives whose `conandata.yml` contains neither
`vectra` nor `requires`. Native editable projects have no archive to inspect.
`direct()`, `all()` and `topological()` batch missing Git checkouts into one Conan
install per query. Repeated queries and subgraphs reuse fetched contents.

### Check build ancestry

`ctx.built_from(result, source)` inspects the result's recorded
[build history](recipes.md#build-history-in-conandatayml) without fetching
its inputs. It follows build edges only. All declared build inputs count,
even if the tool never opened a particular file. With `direct=True` only
immediate build inputs count.

Pass a `Package` to check a particular configuration. Vectra compares the
recipe revision and the Conan package ID when selected. A conflicting
selection in the current graph returns `False`. For a `Ref` in the graph,
Vectra uses the configuration from that graph. Outside the graph, an exact
`Ref("name/version#revision")` checks the recipe revision alone.
A `Package` from outside the graph must carry a package ID. Use its
`ref` explicitly if you only have recipe metadata.
Editable results have no published build history.

### Query a group and its graph

A working recipe can assign a local purpose to each direct input. For example,
a DFT tool needs one design even when its memory and library inputs also
publish RTL models.

```python
from vectra_rtl import RtlSources
from vectra_rtl.filters import has_rtl_inputs, is_macro_package

designs = ctx.build_inputs.group("design")
design = designs.one(RtlSources)
graph = designs.graph(select=has_rtl_inputs, stop_at=is_macro_package)
for package in graph.topological():
    print(package.ref, package.options, [child.ref for child in graph.dependencies(package)])
```

`graph.dependencies()` returns the selected direct roots. Passing a node
from this graph returns its selected direct children. A filtered node
does not create a shortcut edge to its children. A stop point has no
outgoing edges, even if a different path reaches one of those children.

An unknown group is empty. The group restricts where traversal starts.
Descendants need no group assignment. Published recipes and subgraphs
have no access to the working recipe's local group labels.

## Consumer-defined readers

A `Package` represents one resolved Conan package. An `Interface` describes
the part of it a tool uses. Declare a versioned interface for one data
format, or compose several interfaces on the same package with `bind()`.
Both forms work as a recipe's `result`, an input type or a dependency query.

```python
from vectra.api.runtime import Artifact, Interface, Metadata, Package


class Timing(Interface):
    id = "example.timing"
    version = "1.1"
    library = Artifact("liberty")
    corner = Metadata(str)


class Layout(Interface):
    id = "example.layout"
    version = "2.0"
    lef = Artifact()


class PhysicalData(Package):
    timing = Timing.bind()
    layout = Layout.bind()


result = PhysicalData.create(
    timing={"library": lib_path, "corner": "ss"},
    layout={"lef": lef_path},
)
```

With `result = PhysicalData` the recipe publishes two entries under
`vectra.interfaces` in `conandata.yml`. Each has its own version, artifact
roles, metadata and generated schema for declared metadata fields.

An **artifact role** is the name a tool uses to request a file from an
interface. In the example, `library` is a Python field, `liberty` is its
role and the published file might be `cells_ss.lib`. Another reader can
declare `lib = Artifact("liberty")` to access the same file.

Two interfaces can each declare `report = Artifact()`. Use
`chip.timing.report` and `chip.power.report` to read them independently.
The files can have the same basename or use different storage. A package-wide
`chip.file("report")` raises an ambiguity error if the files differ.
Check optional artifacts on their bound interface with `has_output(role)`.

`create()` qualifies repeated roles as `timing.report` and `power.report`
in the flat `Result.outputs` mapping. Use those keys when constructing
`Result` directly. Unique roles keep their short names. For declared
files, `artifact_roles = {"timing.report": "timing.txt", "power.report": "power.txt"}`
maps those keys to names in `artifacts`. Both entries can point to the
same published file. Inside each published interface the role stays
`report`, so consumers can choose their own binding names.

For a composition, the top-level keys of recipe `payload` and `Result.metadata`
must match binding names. Vectra rejects unknown names before publication.
Each individual interface can still carry extra metadata fields.

The composition and its binding names are local Python declarations.
Consumers can choose different names or require a subset of the interfaces.
To extend a composition, subclass it and add bindings. Each ID must occur
once. A binding must refer to a single versioned interface. Keep `id`,
`version`, `Artifact`, `Metadata` and `GitSources` on those individual
interfaces. Either form can define Python methods.

```python
chip = ctx.build_inputs["chip"]
if chip.has_interface(PhysicalData):
    data = chip.interface(PhysicalData)
    print(data.timing.published_version, data.timing.corner, data.layout.lef)

for item in ctx.build_inputs.all(PhysicalData):
    print(item.timing.library, item.layout.lef)
```

`has_interface()` checks that all requested IDs are present, without checking versions
or fetching files. Calling `interface()` checks compatibility for
the requested contracts. A tool can read timing from a package with an
incompatible layout version. Asking for both raises `InvalidPackage`.
The default policy accepts the same major. An extension can override it.
For metadata required across all accepted versions, implement the class
method `validate_metadata(cls, metadata)` and raise `InvalidPackage` on
invalid values. Input preparation, `check_interface()`, reader construction
and publication check these invariants without fetching files. Fields
that an older compatible package can omit stay checked on access.

```python
class MigratingTiming(Timing):
    id = "example.timing"
    version = "2.0"

    @classmethod
    def accepts_version(cls, version: str) -> bool:
        return version in {"1.1", "2.0"}
```

Extensions can use `reader.interface_type("example.timing")` to find the consumer's
declaration by ID, including a bound interface in a composition. The method
returns `None` if the reader declares no such ID. RTL source resolution uses
this lookup for `vectra.rtl` and applies the selected class's `accepts_version()`
and source variable hook. If there is no explicit declaration, the standard
`RtlSources` version policy applies. A custom class can derive directly from
`Interface` and must understand the RTL metadata and files it accepts.

A reader that accepts an older format must understand its fields.
Vectra never imports the producer's classes or selects a different release.
To migrate a composition that already uses `bind()`, change its base class
from `Interface` to `Package`. Packages published with `vectra.interfaces`
remain readable with their existing locks. Older single-schema exports
require republication and a lock refresh.

## Select inputs before downloading files

```python
from vectra.api.runtime import Package


def has_layout(package: Package) -> bool:
    return package.has_output("layout")


layouts = ctx.build_inputs.topological(select=has_layout, metadata_only=True)
for package in layouts:
    print(package.ref, package.file_names)
```

Combine `select`, `stop_at` and `metadata_only` freely. Predicates receive the
selected reader initialized with metadata. Use `ref`, `payload`,
`file_names`, `has_source`, `has_output()` or declared metadata fields.
Use `package.has_interface(Layout)` to test for a published ID before binding a reader. Read file paths and Git sources only from a
materialized result, even if an earlier query downloaded them.

```python
netlist = ctx.build_inputs.one(Netlist)
inputs = ctx.build_inputs.subgraph(netlist)
print(tuple(inputs))  # Direct runtime input names of this netlist
```

The subgraph accepts a direct input with the selected revision, including
a metadata-only result. A transitive package or a package from another
group raises `InvalidPackage`. An inherited pin alone
does not create a runtime edge.

## RtlContext

See [RTL inputs](rtl.md) for target and top selection. A downstream tool
can use `from vectra_rtl import rtl` and call
`rtl.sources(ctx, root=design, target="synth")` for a selected input.

## Validate inputs

Override `validate_inputs()` to reject incompatible input combinations.
Use `self.require_pinned_inputs(PnRResult, PhysicalLibrary)`
to require direct build inputs for all inherited pins of those formats.
The check uses the interface IDs recorded in each pin. A transitive package or a
development input alone cannot satisfy it. The error lists all missing
packages and the stages that supplied their pins. Other formats can
pass through this stage without being declared again.

```python
from vectra.api.errors import InvalidPackage
from vectra.api.runtime import Context
from vectra_physical import Netlist
from vectra_dft import ScanTcl


class LayoutContext(Context):
    def validate_inputs(self) -> None:
        deps = self.build_inputs
        netlist = deps.one(Netlist)
        for scan in deps.all(ScanTcl):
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
inputs recorded separately. [Shared constraints](recipes.md#shared-constraints)
follow build inputs marked `inherit_pins=True` without adding runtime
dependencies to the published graph.
`dev=True` enables development inputs
and disables publication. Vectra captures `conan.lock` at `prepare()`.
If the lock changes, prepare a new execution. The flow is responsible for
keeping the recipe and other working files consistent through publication.

See [a complete transformation](../advanced/stages.md).

## Package

A `Package` exposes the Conan identity, files and available interfaces. The catalog and
publication APIs use [Record](catalog.md#record) for storage metadata.
Use a context input group to obtain packages.
Declare typed fields on an `Interface` subclass.

```python
from pathlib import Path
from vectra.api.runtime import Artifact, Metadata, Interface


class Layout(Interface):
    id = "example.layout"
    version = "1.1"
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

Field names must leave the `Package` API and inherited descriptors accessible.
For a published role named `files`, use an alias such as `bundle = Artifact("files")`.

`ref` identifies the resolved recipe. `package_id` and `options` describe the
selected configuration. They can be `None` when only recipe metadata is available.
`interfaces` lists the published IDs. Each bound interface exposes `published_version`. `has_output(role)`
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
from vectra.api.runtime import Metadata, Interface


class Statistics(BaseModel):
    area: float
    cells: dict[str, int]


class SynthesisReport(Interface):
    id = "example.synthesis-report"
    version = "1.0"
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

Declare a checkout as an interface field.

```python
from vectra.api.runtime import GitSources, Interface


class Scripts(Interface):
    id = "example.scripts"
    version = "1.0"
    sources = GitSources()
```

Publication records the Git URL and exact commit. No separate recipe flag
is needed. Consumers read the repository root from `scripts.sources`, including for a nested recipe in a workspace.
The Git server must retain that commit. The checkout is fetched when the
typed result is requested through either input group.

`GitSources(optional=True)` exposes a checkout when one is tracked and
returns `None` otherwise. The RTL extension uses this form for `rtl.source`
because a project can also supply generated files in its package.
`rtl.sources(...)` builds the compiler inputs.

Any recipe can set `track_sources = True` to record Git coordinates
for development. This alone adds no field to its result. Developers can
open the project with `workspace.open(ref)` or explicitly inspect the raw
record using `catalog.get(ref, with_sources=True)`.

## Result

Calling `create(...)` on an `Interface` or a composite `Package` returns a `Result`. For dynamic file lists, return
`Result(outputs, metadata={}, external_outputs=frozenset())` directly.
`outputs` maps roles or published names to paths. `external_outputs` selects
absolute paths to retain on shared storage. Each interface records its own mapping from artifact roles to published names.

`execution.run()` returns a snapshot with read-only output paths and nested metadata.
JSON arrays become tuples in memory. Keep the files at these paths unchanged
until publication.
