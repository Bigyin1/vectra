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
| `info(ref)` | Returns a metadata-only `Record`. A version-only primary reference selects the latest available revision. |
| `get(ref)` | Fetches package files. Accepts a `Ref`, a recipe reference string or a full binary reference string. |
| `get_with_sources(ref)` | Also obtains the Git checkout when the recipe declares one. |
| `get_result(primary_ref, result_ref)` | Retrieves a named result after checking its relationship to an exact primary revision. Both arguments are `Ref` objects. |
| `resolve_stages(request, *, lock=None, partial=False)` | Selects compatible [StagePins](stages.md#stagepins) for one `ComponentStages` request. Accepts existing pins or a `LockedStages` snapshot. Set `partial=True` to return available results when others are pending. |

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

| Fields | Meaning |
| --- | --- |
| `ref`, `binary_ref`, `is_editable` | Resolved recipe, optional binary reference and workspace status |
| `payload`, `file_names`, `has_source` | Flow-defined `JSON` data, declared artifact names and source availability |
| `files`, `source` | Available paths keyed by artifact name, and the optional local checkout |
| `is_primary`, `primary_ref`, `component`, `stage` | Component ownership and stage identity, where applicable |
| `component_results`, `stage_lock` | Selection policy and optional snapshot published by the primary |
| `schema_version` | Published [result format](../advanced/stages.md#version-a-result) for a downstream stage, otherwise `None` |
| `lineage`, `selected_stages` | Predecessors of this result and selections made for other components |

For the package with the primary role, `is_primary` is true, `primary_ref`
equals `ref` and `stage` is `None`. A downstream result carries its stage
key in `stage` and identifies its owner through `primary_ref`.

`to_dict()` includes local paths when available. `JSON` is the recursive
type alias for payload values. The optional `component_kind` uses
`ComponentKind`. Its `is_macro` property controls RTL macro handling.
Generic components may leave the kind unset.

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
