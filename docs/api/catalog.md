# Catalog, records and workspaces

[API reference](README.md) · [Recipes](recipes.md) · [CLI commands](../cli.md)

```python
from collections.abc import Mapping
from pathlib import Path

from vectra.api.catalog import Catalog
from vectra.api.records import Ref


def published_files(catalog: Catalog, name: str, version: str) -> Mapping[str, Path]:
    metadata = catalog.info(Ref.from_fields(name, version))
    return catalog.get(metadata.ref).files
```

Using `metadata.ref` keeps the revision selected by the first call even if
a newer recipe revision appears between calls.

## Catalog

`vectra.api.catalog.Catalog(home=None, *, remote=None, timeout=60)` uses
the configured Conan client. Pass a path to isolate a Conan home or a
remote name to select a registry. See [Conan profiles](../cli.md#selecting-conan-profiles).

| Call | Result |
| --- | --- |
| `read_recipe(path="conanfile.py")` | Loads a local `PackageRecipe` through Conan. Pass the file path. |
| `prepare(recipe, *, expected=None, dev=False, **options)` | Returns an [Execution](runtime.md#execution) for a working recipe. Access tool inputs through `execution.context`. |
| `context(ref)` | Resolves a published `Ref` and returns its [input context](runtime.md#context). |
| `resolve(project, *, lockfile=None)` | Returns a reusable `Graph`. A working recipe uses its own lockfile. A reference or a typed package accepts a consumer lockfile. A typed package selects the root reader. |
| `info(ref)` | Returns a metadata-only `Record`. A version-only reference selects the latest available revision. |
| `get(ref)` | Fetches package files. Accepts a `Ref`, a recipe reference string or a full binary reference string. |
| `get(ref, with_sources=True)` | Also obtains the declared Git checkout when available. With a binary reference, the installed package must match the exact pin. |

## Graph access for extensions

Tools normally use [context queries](runtime.md#context). An add-on that needs
Conan options or individual edges can reuse the context's graph.

```python
from vectra.api.catalog import Graph

graph = Graph.from_context(ctx)
```

The first access resolves the graph if necessary. Later calls share the same
graph, selected revisions and downloaded files. `graph.with_readers((MyModels,))`
creates a view with local reader defaults and shares that cache.

`graph.dependencies()` lists all direct inputs. Pass `scope="runtime"`,
`"build"` or `"dev"` to select one group in declaration order for typed
recipes. Published packages expose only runtime dependencies.

`graph.reader(ref)` returns the selected Python class or generic `Package`.
Call `graph.walk(roots, select=..., stop_at=...)` with root references to read
metadata in dependency order, including the roots. These low-level predicates
receive `Record` objects. For typed package predicates, use
[context queries](runtime.md#select-inputs-before-downloading-files).
`graph.for_package(package)` scopes queries to the package and its runtime
dependencies, keeping the reader selected by the caller. Passing a `Ref`
uses the graph's reader for that reference.

Conan resolves recipes for the whole graph to enforce versions. During
installation Vectra requests binaries for selected inputs and keeps
indirect Vectra requirements as version constraints. Conan's default binary
skipping must be enabled to avoid downloading unselected archives.

## Ref

`vectra.api.records.Ref("controller/1.0#abc123")` names a recipe. Omit
`#revision` to allow resolution. Use `Ref.from_fields(name, version, revision=None)`
when the fields are already separate. Read `package_name`, `version` and
`revision`, call `without_revision()` for a version-only reference, or use
`to_dict()` to serialize the fields. For `Ref("demo-cpu--dft-rtl/1.0")`,
`component_name` returns `"demo-cpu"`. A standalone package such as
`controller/1.0` has `component_name=None`.

Use `Ref.for_stage("demo-cpu", "dft-rtl", "1.0#abc123")` to build
`demo-cpu--dft-rtl/1.0#abc123`. The last argument accepts an exact version
with an optional recipe revision. The flow supplies the stage name.

A full binary reference includes the package ID and binary revision,
`name/version#RREV:package_id#PREV`. Pass that string directly to `Catalog.get`.

## Record

`vectra.api.records.Record` holds package metadata and any materialized contents.
Use `file_names` to inspect available artifacts before fetching the package.

For a stage result, `conandata.yml` stores the schema ID and version, artifact roles,
file names and flow-defined data. The consumer supplies the Python class.
When a tool requests the result, Vectra resolves the artifact paths and passes
the record to that class. External files retain their declared absolute paths.

| Fields | Meaning |
| --- | --- |
| `ref`, `binary_ref`, `is_editable` | Resolved recipe, optional binary reference and workspace status |
| `package_id`, `options` | Selected Conan configuration and its options, when available |
| `payload`, `file_names`, `has_source` | Flow-defined `JSON` data, declared artifact names and source availability |
| `files`, `source` | Available paths keyed by artifact name, and the optional local checkout |
| `schema_id`, `schema_version` | Published [result format](../advanced/stages.md#version-a-result) for typed results, otherwise `None` |

Use [a context](runtime.md) for typed access. `JSON` is the recursive
type alias for payload values. RTL classification belongs to
[RtlPackage](rtl.md#rtlpackage).

## Workspace

`vectra.api.workspace.Workspace(catalog, path="conanws.yml")` manages
editable recipes. `path` is the absolute workspace file and `members` maps
recipe references to directories.

- `init()` creates the workspace. `add(directory)` registers an existing
  directory containing `conanfile.py` and initializes the workspace if needed.
- `open(ref, directory=None)` obtains or checks a Git checkout and registers
  the package's recipe. The returned `Path` can be nested inside that checkout.
- `remove(directory)` unregisters the recipe and leaves the checkout in place.

## Errors

Catch `vectra.api.errors.CatalogError` at the tool boundary. Handle
`NotFound` for a missing identity, `Conflict` for incompatible selections
and `InvalidPackage` for invalid inputs or package metadata. Preserve the
exception text when reporting a Conan failure.
