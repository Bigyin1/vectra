# Selecting stage results

[Flow development](README.md) · [Stage recipes](stages.md)

A Conan dependency identifies a component release. Each published stage
result records the exact earlier results used to produce it. Together,
these form its **stage history**. Different histories can share a release.
Use `vectra.lock` on the consuming primary to reuse the same results across runs.

## Define the available stages

Declare `final_stage` and return the available recipe types from the
dependency's primary recipe. Vectra uses those types from the Conan graph
to derive the stage names, input alternatives and package coordinates.
A verification stage that consumes the final result does not participate
in its selection.

For example, `context.stage_plan.components["demo-cpu"].graph` shows the
possible direct inputs of each CPU stage.
The selected history contains only the alternatives actually consumed.
A flow that builds a graph outside its recipes can supply direct edges to
[`ComponentStages`](../api/stages.md#componentstages) and pass the resulting `StagePlan` to the CLI.

## Choose a branch

Only the consuming primary declares version constraints in its `conanfile.py`.
For example, the SoC can require a particular CPU DFT result while leaving
the synthesis and PnR versions open.

```python
from vectra_stub_flow import HardMacro


class SoC(HardMacro.PrimaryRecipe):
    name = "demo-soc"
    version = "1.0"
    requires_packages = ("demo-cpu/1.0",)
    stage_constraints = {"demo-cpu": {HardMacro.Stage.DFT_RTL: "1.1"}}
```

Without a lock Vectra selects the newest compatible **final result** in
Conan version order. A newer unfinished branch cannot displace a ready
result. An explicit stage also selects its predecessors. All inputs must agree
on shared predecessors, the primary revision and its Conan package ID.
Use consistent version numbering because some registries collapse equivalent
spellings such as `1.0` and `1.0.0` in searches.

### Partial snapshots

`context.stage_plan.freeze(catalog).save(soc_recipe.stage_lockfile)` records the final stage,
explicit selections and their ancestors. For a partially published CPU the
`stages` mapping in `vectra.lock` might look like this, with abbreviated refs.

```yaml
stages:
  dft-rtl: demo-cpu-dft-rtl/1.1#abc:123#def
  synth: demo-cpu-synth/2.1#abc:123#def
  scan-tcl: null
  route: null
```

A null entry records a pending result. Until synthesis is published, the
lock leaves the choice of RTL or DFT-RTL open unless the primary explicitly
pins DFT. A synthesis result built directly from RTL adds no DFT entry.
`stage-lock --update` fills gaps while preserving previous selections.

### Across repositories

Publishing embeds the primary's constraints and snapshot. Downstream
contexts merge the exact choices inherited through all direct inputs.
`run_stage` records results requested during execution when publishing,
including selections made without a primary snapshot.

Changing a local lock has no effect on a published primary. Publish a new
primary revision and update the consuming Conan locks to propagate changes.

## Manage a snapshot

| Command | Behavior |
| --- | --- |
| `stages COMPONENT [--verbose]` | Show published histories, mark selected results and optionally include binary references and rejection reasons. |
| `stage-lock` | Create a snapshot of the primary's dependencies or validate the existing one. |
| `stage-lock --update` | Fill compatible `null` entries while preserving all existing pins. |
| `stage-lock --refresh` | Recompute all selections under the current primary constraints. |
| `stage-lock --refresh --component demo-cpu` | Select the newest compatible final result and its history for one component. |

Use `stage-lock --update` to complete a branch and `stage-lock --refresh --component demo-cpu`
to select a newer final result and its history. If the newer result requires
different intermediate versions, only a refresh can change them.

Run these commands against the primary using `--recipe FILE`. Only that recipe
owns `vectra.lock`, located beside its `conanfile.py`. The optional `--config`
has no effect on the lock path. Component refresh keeps the exact primary
revision, Conan package ID and all other component selections. It requires a
completed final result. Failed updates leave the file untouched.

A missing stage stays unavailable until an explicit update. The regular
`lock` command manages `conan.lock` independently for each recipe.

[Explore the CPU branches](../stub-flow.md#cpu-branches).
