# Selecting stage results

[Flow development](README.md) · [Stage recipes](stages.md)

A Conan dependency identifies a component release. Each published stage
result records the exact earlier results used to produce it. Together,
these form its **stage history**. Different histories can share a release.
Use `components.lock` on the consuming primary to reuse the same results across runs.

## Define the available stages

Declare `primary_stage`, `stages` and `final_stages` on the component recipe.
A final stage identifies a coherent set of results for a consumer.
Later verification or reporting stages can run independently.

The stub macro offers `final_stages = (PnR, PnRWithScan)`. The consuming
primary chooses one per component in `dependency_finals`. With a single
available final, the choice is implicit. Ordinary RTL-only tools can run
without choosing a physical result. A missing choice among multiple finals
stops stage selection and lock creation.

For example, `context.stage_plan.components["demo-cpu"].graph` shows the
possible direct inputs of each CPU stage.
The selected history contains only the alternatives actually consumed.
A flow that builds a graph outside its recipes can supply direct edges to
[`ComponentStages`](../api/stages.md#componentstages) and pass the resulting `StagePlan` to the CLI.

## Read results after a flow change

The current flow defines the inputs for new runs. Published results keep
their original predecessors. If a team inserts an optimization stage before
PnR, the existing layout remains usable. Its snapshot keeps the exact binaries
that produced it. Updating that snapshot cannot attach a later optimization
run to the old layout.

The primary revision, package ID, explicit version constraints and locked
references still apply. Once a tool requests a typed result, Vectra checks
its [format](stages.md#version-a-result). A major mismatch stops the tool
even if an older release would match. Requesting an intermediate stage
absent from the selected history also fails.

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
    dependency_finals = {"demo-cpu": HardMacro.PnRWithScan}
    stage_constraints = {"demo-cpu": {HardMacro.DftInsertion.name: "1.1"}}
```

Without a snapshot or an inherited selection, Vectra chooses the newest
compatible **final result** that satisfies the primary's constraints in
Conan version order. A newer unfinished branch cannot displace a ready
result. An explicit stage also selects its predecessors. All inputs must agree
on shared predecessors, the primary revision and its Conan package ID.
Use consistent version numbering because some registries collapse equivalent
spellings such as `1.0` and `1.0.0` in searches.

## Pin stage results with `components.lock`

Consider the controller in the [small SoC example](../../README.md#use-components-in-a-small-soc).
The controller team can change a synthesis script and run PnR again without
changing the RTL. Both branches below start from the same controller release.

```mermaid
---
config: {layout: elk, flowchart: {curve: linear}, elk: {lineHops: arc}}
---
flowchart LR
    rtl["RTL 1.0"] --> a["Synthesis 2.1"] --> b["PnR 3.2"]
    rtl --> c["Synthesis 2.2"] --> d["PnR 3.3"]
```

Each result records the exact inputs used to produce it. Selecting PnR 3.2
also selects Synthesis 2.1. A system tool requesting the controller netlist
gets that version even when Synthesis 2.2 is available.

| File | Owner | What it pins |
| --- | --- | --- |
| `conan.lock` | Each recipe | Conan recipe revisions for its dependencies, including the controller RTL revision in the system's graph |
| `components.lock` | The consuming component's primary recipe | The selected stage binaries for each dependency, tied to its exact primary revision and Conan package ID |

Suppose the SoC team runs `stage-lock` before PnR 3.3 is published.
The command writes `components.lock` beside the SoC's primary recipe.
The example uses shortened IDs.

```yaml
version: 2
components:
  controller:
    primary: controller/1.0#abc123
    package_id: d01234
    stages:
      synth: controller-synth/2.1#abc456:d05678#ef01
      pnr: controller-pnr/3.2#abc789:d09012#ef02
```

Commit the snapshot to keep the SoC on PnR 3.2 after 3.3 appears.
To adopt PnR 3.3 and Synthesis 2.2 together, run
`stage-lock --refresh --component controller` once 3.3 is the newest
compatible result. The controller RTL revision, its package ID and the
other components stay fixed.

### Partial snapshots

`context.stage_plan.freeze(catalog).save(soc_recipe.stage_lockfile)` records the final stage,
explicit selections and their ancestors. For a partially published CPU the
`stages` mapping in `components.lock` might look like this, with abbreviated refs.

```yaml
stages:
  dft-rtl: demo-cpu-dft-rtl/1.1#abc:123#def
  synth: demo-cpu-synth/2.1#abc:123#def
  scan-tcl: null
  pnr-with-scan: null
```

A null entry records a pending result. The selected final key is present even
when its result is missing. Vectra only compares versions within that stage.
To change the final, update `dependency_finals` and run
`stage-lock --refresh --component demo-cpu`.

While the final is pending, the stub flow checks `requires_scan_tcl` on
netlist candidates using Conan metadata. A newer non-scan synthesis cannot
fill the synthesis slot for PnRWithScan. An incompatible explicit pin fails.
Until synthesis is published, the
lock leaves the choice of RTL or DFT-RTL open unless the primary explicitly
pins DFT. A synthesis result built directly from RTL adds no DFT entry.
`stage-lock --update` fills gaps while preserving previous selections.

### Across repositories

Publishing embeds the primary's final choices, constraints and snapshot. Downstream
contexts merge the exact choices inherited through all direct inputs.
`run_stage` records results requested during execution when publishing,
including selections made without a primary snapshot.

Changing a local lock has no effect on a published primary. Publish a new
primary revision and update the consuming Conan locks to propagate changes.

When Conan selects a workspace checkout of the primary, downstream tools
read `components.lock` next to that checkout's `conanfile.py`. They cannot
update it. If the file is absent, inherited selections still apply and
Vectra chooses the newest compatible result for any remaining dependency.
An invalid snapshot or a conflict with upstream results stops selection.

## Manage a snapshot

| Command | Behavior |
| --- | --- |
| `stages COMPONENT [--verbose]` | Show published histories, mark selected results and optionally include binary references and rejection reasons. |
| `stage-lock` | Create a snapshot of the primary's dependencies or validate the existing one. |
| `stage-lock --update` | Fill compatible `null` entries while preserving all existing pins. |
| `stage-lock --refresh` | Recompute all selections under the current primary constraints. |
| `stage-lock --refresh --component demo-cpu` | Select the newest compatible final result and its history for one component. |

Run these commands against the primary using `--recipe FILE`. Only that recipe
owns `components.lock`, located beside its `conanfile.py`. The optional `--config`
has no effect on the lock path. Component refresh keeps the exact primary
revision, Conan package ID and all other component selections. It requires a
completed final result. Failed updates leave the file untouched.

A missing stage stays unavailable until an explicit update. The regular
`lock` command manages `conan.lock` independently for each recipe.

[Explore the CPU branches](../stub-flow.md#cpu-branches).
