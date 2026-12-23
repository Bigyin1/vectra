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

A working `Execution` owns one context for its lifetime. Use it to select
inputs and check their relationships. Multiple tools can share that context
and its resolved graph. Pass settings specific to one tool directly to that
tool. A recipe can choose a context type for shared project-specific queries. A published package contains
artifacts and metadata. Its consumer opens a fresh context for the selected
graph without loading the producer's Python context.

A tool can read the context directly or accept plain Python arguments.
For example, the [synthesis recipe](extensions.md#use-synthesis-without-a-flow)
selects `SynthesisInputs` from the context. The tool takes those arguments
and an output directory. The execution validates the returned `Result`.

Pass `execution.context` to development tools. The transformation receives
that same object. It exposes `ref`, `options` (resolved Conan options),
`dev` and, for working recipes, `recipe_dir`. The recipe selects a context
subclass through [Transformation](recipes.md#transformation) or `context_type`.

`ctx.package` describes the selected root. In a working project it exposes the
declared files and metadata available before running the transformation.
For a release it reads the selected package lazily. `ctx.working` identifies
the local project. Use `ctx.for_package(design)` to scope a tool to a selected
package and its runtime dependencies. Both contexts share the Conan resolution
and downloaded files. Use `ctx.interface_type(package, interface_id)` to
look up the selected reader, including declarations on working tuples.
See [selective downloads](catalog.md#graph-access-for-extensions).

### Tool parameters

Pass settings for a working execution without defining a context subclass.

```python
execution = catalog.prepare(recipe, parameters={"mode": "fast", "jobs": 4})
ctx = execution.context
check_inputs(ctx)
result = execution.run()  # The transformation also sees ctx.parameters["mode"].
```

The recipe can supply defaults in `context_options()["parameters"]`.
Explicit keys win. Vectra copies the top-level mapping and makes it read-only.
Keys are strings. Values can be Python objects and remain shared with the
caller. These settings stay local to the execution. A published context or
`ctx.for_package(...)` starts with empty parameters. Only Conan options
(`ctx.options`) participate in Conan's option selection. If a setting
distinguishes published variants, model it in the package identity.

### Query dependencies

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
| `deps.one(Netlist, declared_only=True)` | Require one direct input explicitly requesting the netlist interface |
| `deps.all(Netlist, declared_only=True)` | All direct inputs requesting that interface |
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

By default `one()` and `all()` search the interfaces offered by each producer.
With `declared_only=True`, the working recipe must also request all the
queried interface IDs on that input. The requested reader still validates
versions and metadata. This filter combines with `group()` and the optional
name in `one()`. Published graphs, dependency subgraphs and plain Conan
requirements have no local typed declarations and yield no matches with
this filter.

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
`direct()`, `all()` and `topological()` batch missing Git checkouts
through Conan’s source API. Repeated queries and subgraphs reuse fetched contents.

### Check build ancestry

Use `ctx.build_dependencies(package)` to inspect the build inputs of a
published package in the resolved graph. Pass a `Package` or a `Ref`.
For example, a PnR recipe can check which macro layouts synthesis used.

```python
from vectra_physical import Netlist, PnRResult

netlist = ctx.build_inputs.one(Netlist)
history = ctx.build_dependencies(netlist)
for layout in history.all(PnRResult):
    print(layout.ref, layout.package_id)

for ancestor in history.topological():
    print(ancestor.ref)
```

Indexing, `one()`, `all()` and `direct()` inspect direct build inputs.
`subgraph()`, `topological()` and `graph()` follow only build edges.
By comparison, `ctx.build_inputs.topological()` starts at the working
recipe's build inputs and follows their runtime dependencies.

The history query reads metadata from the existing Conan graph, including
recipes whose binaries Conan skipped. It does not retrieve files or run
another resolution. `prefetch=True` raises `InvalidPackage`. Local groups,
reader declarations and `dev` inputs stay with the producer. For the
working recipe use `ctx.build_inputs`.

`ctx.built_from(result, source)` traverses the [selected build graph](recipes.md#build-ancestry)
without downloading the input archives. It follows build edges only. All declared build inputs count,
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
publish RTL models. Extension functions can accept a `Dependencies` selection
or a `DependencyGraph` from `vectra.api.runtime`. The flow chooses the names
of the groups and passes the selected inputs to those functions.

```python
from vectra.api.runtime import Dependencies, DependencyGraph
from vectra_rtl import RtlSources
from vectra_rtl.filters import has_rtl_inputs

designs: Dependencies = ctx.build_inputs.group("design")
design = designs.one(RtlSources)
graph: DependencyGraph = designs.graph(
    select=has_rtl_inputs, stop_at=lambda p: not has_rtl_inputs(p)
)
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
format. Publish multiple formats by listing them in a recipe. A consumer
can require several on the same package by declaring a local reader.

```python
from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Artifact, Interface, Metadata, Package, Result


class Timing(Interface):
    id = "example.timing"
    version = "1.1"
    library = Artifact("liberty")
    corner = Metadata(str)


class Layout(Interface):
    id = "example.layout"
    version = "2.0"
    lef = Artifact()


class LibraryRecipe(PackageRecipe):
    result = (Timing, Layout)


def library_result(lib_path, lef_path):
    return Result.combine(
        Timing.create(library=lib_path, corner="ss"),
        Layout.create(lef=lef_path),
    )


class PhysicalData(Package):
    requires_interfaces = (Timing, Layout)
```

The recipe publishes two entries under `vectra.interfaces` in
`conandata.yml`. Each has its own version, artifacts and metadata.
`Result.combine()` accepts individual results in any order. Vectra
checks the set of interfaces against the recipe before publishing.
Use `result = Timing` for one interface.

An **artifact role** is the name a tool uses to request a file from an
interface. In the example, `library` is a Python field, `liberty` is its
role and the published file might be `cells_ss.lib`. Another reader can
declare `lib = Artifact("liberty")` to access the same file.

Two interfaces can each declare `report = Artifact()`. Read them with
`chip.interface(Timing).report` and `chip.interface(Power).report`.
A package-wide `chip.file("report")` raises an ambiguity error if the files differ.

`Result.combine()` prefixes repeated artifact roles with the interface ID,
for example `example.timing.report`. Unique roles keep their short names.
For declared files, `artifact_roles` maps each such key to an entry in
`artifacts`. Vectra rejects unknown roles and undeclared file names when
loading the recipe. For a multi-interface recipe, use interface IDs as
keys in `payload`. Inside the published interface the role stays `report`.

A reader's `requires_interfaces` lists the interfaces needed on one package. Subclasses
add requirements to those inherited from their bases. Each ID must occur
once. A recipe's Conan `requires` lists dependencies on other packages.

```python
chip = ctx.build_inputs["chip"]
if chip.has_interface(PhysicalData):
    data = chip.interface(PhysicalData)
    print(data.interface(Timing).corner, data.interface(Layout).lef)

for item in ctx.build_inputs.all(PhysicalData):
    print(item.interface(Timing).library, item.interface(Layout).lef)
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
declaration by ID, including the interfaces required by a reader. The method
returns `None` if the reader declares no such ID. RTL source resolution uses
this lookup for `vectra.rtl` and applies the selected class's `accepts_version()`
and source variable hook. If there is no explicit declaration, the standard
`RtlSources` version policy applies. A custom class can derive directly from
`Interface` and must understand the RTL metadata and files it accepts.

A reader that accepts an older format must understand its fields.
Vectra never imports the producer's classes or selects a different release.
When migrating, replace named interface bindings with a tuple on the
recipe and use `package.interface(T)` for access. Use interface IDs for
metadata and for qualifying repeated artifact roles. Existing releases
retain their published per-interface data.

## Package tags

A producer can publish optional, case-sensitive strings with `tags = ("vendor.sram",)`.
Consumers see a frozen set in `package.tags`, empty by default. Tags have no
effect on interface matching or version checks.

Use a working recipe's input groups when the project knows each dependency's
purpose. A memory and a technology library can expose the same interfaces
and both can omit tags.

```python
memories = ctx.build_inputs.group("memories").all(PhysicalData)
libraries = ctx.build_inputs.group("technology").all(PhysicalData)
```

For a published graph, the flow can supply its own selection rule. This
example recognizes two producers' labels before any files are downloaded.

```python
def is_memory(package: Package) -> bool:
    return bool(package.tags & {"compiled-memory", "vendor.sram"})


memories = ctx.dependencies.topological(interface=PhysicalData, select=is_memory)
```

Only this filter skips unlabelled packages. To include every package that
provides the requested interfaces, omit `select`. Use `stop_at` separately
when a match should also stop traversal of its children.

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
group raises `InvalidPackage`.

## RtlContext

See [RTL inputs](rtl.md) for target and top selection. A downstream tool
can use `from vectra_rtl import rtl` and call
`rtl.sources(ctx, root=design, target="synth")` for a selected input.

## Validate inputs

Override `validate_inputs()` to reject incompatible input combinations.
For example, the flow can require a scan script to have been built
from the chosen netlist.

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

Publication returns a `Record`. The standalone recipe keeps both runtime and
build dependencies in the [Conan graph](recipes.md#shared-constraints).
Only runtime inputs become dependencies of the published context.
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

Calling `create(...)` on an `Interface` returns a `Result`. For dynamic file lists, return
`Result(outputs, metadata={}, external_outputs=frozenset())` directly.
`outputs` maps roles or published names to paths. `external_outputs` selects
absolute paths to retain on shared storage. Each interface records its own mapping from artifact roles to published names.

`execution.run()` returns a snapshot with read-only output paths and nested metadata.
JSON arrays become tuples in memory. Keep the files at these paths unchanged
until publication.
