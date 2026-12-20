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
a newer primary revision appears between calls.

## Catalog

`vectra.api.catalog.Catalog(home=None, *, remote=None, timeout=60)` uses
the configured Conan client. Pass a path to isolate a Conan home or a
remote name to select a registry. See [Conan profiles](../cli.md#selecting-conan-profiles).

| Call | Result |
| --- | --- |
| `read_recipe(path="conanfile.py")` | Loads a local `PackageRecipe` through Conan. Pass the file path. |
| `context(recipe, *, expected=None, **options)` | Prepares a [tool context](runtime.md#open-a-tool-context) for a recipe or a primary `Ref`. Options go to a working primary's context constructor. |
| `resolve(project, *, lockfile=None)` | Returns a reusable `Graph`. A working recipe uses its own lockfile. A reference accepts a consumer lockfile. |
| `info(ref)` | Returns a metadata-only `Record`. A version-only primary reference selects the latest available revision. |
| `get(ref)` | Fetches package files. Accepts a `Ref`, a recipe reference string or a full binary reference string. |
| `get(ref, with_sources=True)` | Also obtains the declared Git checkout when available. With a binary reference, the installed package must match the exact pin. |
| `get_result(primary_ref, result_ref)` | Retrieves a named result after checking its relationship to an exact primary revision. Both arguments are `Ref` objects. |

## Ref

`vectra.api.records.Ref("controller/1.0#abc123")` names a recipe. Omit
`#revision` to allow resolution. Use `Ref.from_fields(name, version, revision=None)`
when the fields are already separate. Read `package_name`, `version` and
`revision`, call `without_revision()` for a version-only reference, or use
`to_dict()` to serialize the fields.

A full binary reference includes the package ID and binary revision,
`name/version#RREV:package_id#PREV`. Pass that string directly to `Catalog.get`.

## Record

`vectra.api.records.Record` holds package metadata and any materialized contents.
Use `file_names` to inspect available artifacts before fetching the package.

For a stage result, `conandata.yml` stores the schema version, artifact roles,
file names and flow-defined data. The installed flow supplies the Python class.
When a tool requests the result, Vectra resolves the artifact paths and passes
the record to that class. External files retain their declared absolute paths.

| Fields | Meaning |
| --- | --- |
| `ref`, `binary_ref`, `is_editable` | Resolved recipe, optional binary reference and workspace status |
| `payload`, `file_names`, `has_source` | Flow-defined `JSON` data, declared artifact names and source availability |
| `files`, `source` | Available paths keyed by artifact name, and the optional local checkout |
| `is_primary`, `primary_ref`, `component`, `stage` | Component ownership and stage identity, where applicable |
| `component_results` | Results requested by the primary |
| `schema_version` | Published [result format](../advanced/stages.md#version-a-result) for a typed primary or downstream result, otherwise `None` |

For the package with the primary role, `is_primary` is true, `primary_ref`
equals `ref` and `stage` is `None`. A downstream result carries its stage
key in `stage` and identifies its owner through `primary_ref`.

`to_dict()` includes local paths when available. It exposes the published
snapshot (`stage_lock`), predecessor history (`lineage`) and dependency
selections (`selected_stages`) when present. Use [a context](stages.md)
for typed access to the selected results. `JSON` is the recursive
type alias for payload values. RTL-specific classification is available
on [RtlPackage](rtl.md#rtlpackage).

## Workspace

`vectra.api.workspace.Workspace(catalog, path="conanws.yml")` manages
editable recipes. `path` is the absolute workspace file and `members` maps
recipe references to directories.

- `init()` creates the workspace. `add(directory)` registers an existing
  directory containing `conanfile.py` and initializes the workspace if needed.
- `open(ref, directory=None)` obtains or checks a Git checkout and registers
  the package's recipe. The returned `Path` can be nested inside that checkout.
- `remove(directory)` unregisters the recipe and leaves the checkout in place.

An editable stage with a transformation can supply its
[last successful local result](runtime.md#local-results-in-a-workspace).
Adding the recipe does not build it.

## Errors

Catch `vectra.api.errors.CatalogError` at the tool boundary. Handle
`NotFound` for a missing identity, `Conflict` for incompatible selections
and `InvalidPackage` for invalid inputs or package metadata. Preserve the
exception text when reporting a Conan failure.
