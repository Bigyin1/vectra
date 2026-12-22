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
| `prepare(recipe, *, expected=None, dev=False, parameters=None, **options)` | Returns an [Execution](runtime.md#execution) for a working recipe. Pass [per-run settings](runtime.md#tool-parameters) in `parameters`. Access tool inputs through `execution.context`. |
| `context(ref, *, lockfile=None)` | Resolves a published `Ref` or typed `Package` and returns its [input context](runtime.md#context). |
| `resolve(project, *, lockfile=None)` | Returns a reusable `Graph`. A working recipe uses its own lockfile. A reference or a typed package accepts a consumer lockfile. A typed package selects the root reader. |
| `info(ref)` | Selects a binary with the current profile and returns a metadata-only `Record` including its package ID. A version-only reference selects the latest available revision. |
| `get(ref)` | Fetches package files. Accepts a `Ref`, a recipe reference string or a full binary reference string. |
| `get(ref, with_sources=True)` | Also obtains the declared Git checkout when available. With a binary reference, the installed package must match the exact pin. |

## Graph access for extensions

Use the [context](runtime.md#context) to select packages before accessing files.
The following example downloads only selected archives without Git checkouts.

```python
design = ctx.build_inputs["design"]
subtree = ctx.for_package(design)
graph = subtree.dependencies.graph(metadata_only=True)
selected = [p for p in graph.topological() if p.has_output("model")]
subtree.materialize(selected, sources=())
models = [p.file("model") for p in selected]
```

`materialize(packages)` uses each bound reader's Git source declaration.
Pass a subset of the selected packages in `sources` to request specific
checkouts. Bound interfaces share the loaded files. A second query on the
same context reuses downloaded data. `source_directory(package)` locates
the recipe inside a materialized checkout, including a nested recipe.
`source_variables(package, interface, directory)` calls the local recipe hook
or the consumer's hook for a published format.

Conan resolves recipes for the whole graph to enforce versions. During
installation Vectra requests binaries for selected inputs and keeps
indirect Vectra requirements as version constraints. Conan's default binary
skipping must be enabled to avoid downloading unselected archives.

## Ref

`vectra.api.records.Ref("controller/1.0#abc123")` names a recipe. Omit
`#revision` to allow resolution. Use `Ref.from_fields(name, version, revision=None)`
when the fields are already separate. Read `package_name`, `version` and
`revision`, call `without_revision()` for a version-only reference, or use
`to_dict()` to serialize the fields. Vectra treats `--` as part of the Conan name.
Stub Flow provides `stage_ref(component, stage, version)` and
`component_name(ref)` in `vectra_stub_flow.inputs`.

A full binary reference includes the package ID and binary revision,
`name/version#RREV:package_id#PREV`. Pass that string directly to `Catalog.get`.

## Record

`vectra.api.records.Record` holds package metadata and any materialized contents.
Use `file_names` to inspect available artifacts before fetching the package.

For a stage result, `conandata.yml` stores the interface IDs and versions,
artifact roles and metadata schemas. The selected binary provides the file
names and flow-defined data through [Conan metadata](recipes.md#binary-build-history). The consumer supplies the Python class.
When a tool requests the result, Vectra resolves the artifact paths and passes
the record to that class. External files retain their declared absolute paths.

| Fields | Meaning |
| --- | --- |
| `ref`, `binary_ref`, `is_editable` | Resolved recipe, optional binary reference and workspace status |
| `package_id`, `options` | Selected Conan configuration and its options, when available |
| `payload`, `file_names`, `has_source` | Flow-defined `JSON` data, declared artifact names and source availability |
| `files`, `source` | Available paths keyed by artifact name, and the optional local checkout |
| `interfaces` | Published interface IDs mapped to version, file roles, metadata and its JSON schema |

Use [a context](runtime.md) for typed access. `JSON` is the recursive
type alias for payload values. RTL classification belongs to
[RtlSources](rtl.md#rtlsources).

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
