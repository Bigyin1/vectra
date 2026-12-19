# Stage selection and locks

[API reference](README.md) · [Selection guide](../advanced/selection.md) · [Contexts](runtime.md)

Import these types from `vectra.api.stages`. A flow describes possible
connections between stages. A published result records the connections
actually used. A consumer can save that choice for later runs.

## StagePlan

Use `context.stage_plan` for a plan derived from the resolved dependencies.
`components` maps primary package names to [ComponentStages](#componentstages).
A component whose primary already provides all its artifacts needs no entry.

```python
from vectra.api.records import Record
from vectra.api.runtime import RecipeContext


def fetch_result(context: RecipeContext, component: str, stage: str) -> Record:
    plan = context.stage_plan
    pins = plan.resolve_component(context.catalog, component)
    return pins.result(context.catalog, stage)
```

`resolve_component(catalog, name)` selects one dependency's history.
`resolve(catalog)` returns a dictionary of selections for the entire plan.
Selection reads metadata. `pins.result` retrieves the chosen binary.

`StagePlan(components, path=None, inherited={}, snapshot=None)` gives the
working primary a writable `path` to `components.lock`. Downstream stages
receive a read-only `snapshot` and the pins inherited from their inputs.
For a workspace primary, Vectra reads the snapshot beside its `conanfile.py`.
For a published primary, Vectra uses the snapshot in the package metadata.

`locked(exact=True)` checks the component set and returns lock
entries, or an empty mapping when there is no snapshot. With `exact=False`
the stored snapshot may include additional components.

### Saving a snapshot

`freeze(catalog, *, update=False, refresh=False, component=None)` requires
a local primary path. It returns a `StageLock`. Write it explicitly with
`lock.save(recipe.stage_lockfile)`.

| Arguments | Effect |
| --- | --- |
| Defaults | Create a selection or validate the current snapshot |
| `update=True` | Fill pending results while retaining existing pins |
| `refresh=True` | Choose again under the current version constraints |
| `refresh=True, component="controller"` | Replace just this branch with a completed result for the same primary revision and package ID |

Use either update or refresh in one call. See [partial snapshots](../advanced/selection.md#partial-snapshots).

## ComponentStages

`ComponentStages.from_recipe(recipe, ref, package_id, constraints, *, final=None)` takes
a primary recipe **class**, its exact `Ref`, a Conan package ID and a map
of stage keys to required versions. Pass `final` when the component offers
several handoffs. It derives the graph from the flow's
[recipe declarations](recipes.md#stagerecipe).

Flows with an external graph can construct
`ComponentStages(primary, package_id, final_stage, packages, constraints={}, graph={})`.
`packages` maps stage keys to Conan names. `graph` maps each downstream
stage to its possible predecessor stages. An empty predecessor tuple denotes
a stage fed by the primary package.

- `primary_stage` names the input key for the primary package. `inputs`
  retains the required slots and their alternatives for recipe-derived graphs.
- `ancestors` maps stages to transitive predecessors in dependency order.
  `targets` lists the stages needed for the final result and explicit constraints.
  `snapshot_names(pins=None)` keeps the published history and uses the
  current graph to identify missing inputs for pending stages.
- `result(catalog, stage=None, *, lock=None)` fetches the final or a specified
  intermediate `Record`. A partial lock can supply a pinned intermediate
  before the final result exists.

## StagePins

`StagePins(primary=..., package_id=..., stages=...)` stores the exact primary
reference as a string and a map from stage keys to full binary references.

- `result(catalog, stage)` retrieves one selected binary, bypassing editable substitutions.
- `with_stage(name, binary)` and `merge(other)` return new selections.
  Conflicting binaries or different primary configurations raise `Conflict`.
- `check_versions(constraints, partial=True)` checks present stages.
  Pass `partial=False` to require every constrained stage.

## LockedStages

This snapshot entry also permits `None` for a pending result. `pins()` returns
only available selections. `require(name)` returns those pins after checking
that the requested stage was declared and available when locked.

## StageLock

`StageLock(components=...)` groups `LockedStages` by component name.
`StageLock.load(path)` validates the versioned YAML. `save(path)` writes
a replacement snapshot. The consuming primary owns this file. Conan's
`conan.lock` independently pins the recipe dependencies.
