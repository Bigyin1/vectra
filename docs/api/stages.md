# Selecting dependency results

[API reference](README.md) · [Selection rules](../advanced/selection.md)

The [primary recipe](recipes.md#stagerecipe) owns `components.lock`.
Selection follows single-stage dependencies to the first component with
a separate final stage on each path. The default request is that final
stage at `"latest"`. Use `component_results` to pin it or request other results.

## Lock the requested results

```python
from vectra.api.catalog import Catalog
from vectra.api.recipes import StageRecipe

catalog = Catalog()
owner = catalog.read_recipe("conanfile.py")
assert isinstance(owner, StageRecipe) and owner.is_primary
path = owner.lock_components(catalog)
```

| Call | Effect |
| --- | --- |
| `owner.lock_components(catalog)` | Create a snapshot or validate the existing one without rewriting it |
| `owner.lock_components(catalog, update=True)` | Fill pending results, preserving earlier selections |
| `owner.lock_components(catalog, refresh=True)` | Reselect all requested results |
| `owner.lock_components(catalog, refresh=True, component="demo-cpu")` | Refresh just the CPU results for the same primary revision and package ID |

All calls return the path to `components.lock`. A targeted refresh requires
an existing snapshot and a complete replacement. Publishing a primary
validates its requests and any existing snapshot. Publication never creates
a lock or replaces pending results.

## Read a stage result

For the [SoC recipe](../advanced/selection.md#request-results-from-a-dependency),
the requested CPU layout also identifies the synthesis result used to build it.

```python
from vectra_stub_flow import HardMacro

context = catalog.context(owner)
cpu = context.components["demo-cpu"]
print(sorted(cpu.selected_stages))
layout = cpu.result(HardMacro.PnR)  # BackendResultPackage
netlist = cpu.result(HardMacro.Synthesis)  # NetlistPackage
atpg = layout.atpg_simulation_data
path = netlist.netlist
```

Use `cpu.result()` for the default final result. The static type is
`Record | Package`. Passing a concrete `Stage[T]` returns `T`. Use the
stage object for every explicit query.

`cpu.selected_stages` returns the names in the
selected history, including the primary and any explicitly selected side
branches. Pending results are absent. For a direct RTL to synthesis to PnR
path the set is `{"rtl", "synth", "pnr"}`. Inspecting the set can resolve
metadata but downloads no artifacts and records no consumption.
`cpu.primary` reads the raw primary record.
A missing or pending stage raises an error. Repeated reads reuse the
[context's selection](runtime.md#recipecontext) and fetched packages.
