# Selecting dependency results

[API reference](README.md) · [Selection rules](../advanced/selection.md)

The consuming [component recipe](recipes.md#componentrecipe) declares the
results its tools need in `component_results`. The primary owns the only
`components.lock` for that component.

## Lock the requested results

```python
from vectra.api.catalog import Catalog
from vectra.api.recipes import ComponentRecipe

catalog = Catalog()
owner = catalog.read_recipe("conanfile.py")
assert isinstance(owner, ComponentRecipe)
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

## Read a named result

For the [SoC recipe](../advanced/selection.md#request-results-from-a-dependency),
the requested CPU layout also identifies the synthesis result used to build it.

```python
from vectra_stub_flow import HardMacro

context = catalog.context(owner)
cpu = context.components["demo-cpu"]
layout = cpu.result(HardMacro.PnRWithScan)  # BackendResultPackageWithScan
netlist = cpu.result(HardMacro.Synthesis)  # NetlistPackage
atpg = layout.atpg_simulation_data
path = netlist.netlist
```

`cpu.result(stage)` accepts a downstream `Stage[T]` and returns `T` after
checking the producer and format. Pass the stage object for an intermediate
result such as synthesis. String lookup works for the primary and explicitly
requested stages, e.g. `cpu.result("pnr-with-scan")`, with static type
`Record | Package`.
Use `cpu.primary` to read the component's primary record. Use [components.all()](runtime.md#recipecontext) to request a type
across components. Both calls reuse the same selection and cached packages.
A stage that is pending or absent from the selected history raises an error.
