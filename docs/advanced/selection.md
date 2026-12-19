# Selecting stage results

[Flow development](README.md) · [Stage recipes](stages.md)

A Conan dependency identifies a component release. Each published stage
result records the exact earlier results used to produce it. Together,
these form its **stage history**. Different histories can share a release.
Use `components.lock` on the consuming primary to reuse the same results across runs.

## Request results from a dependency

A component with a separate final stage supplies that result by default.
Selection follows each path through single-stage dependencies and stops
at the first such component. Reading only primary sources requires no
published final. The consuming primary can override a version or add a
separate request through `component_results`.

```python
from vectra_stub_flow import HardMacro


class SoC(HardMacro.RtlRecipe):
    name = "demo-soc"
    version = "1.0"
    requires_packages = ("demo-cpu/1.0",)
    component_results = {"demo-cpu": {HardMacro.PnR: "latest"}}
```

Use `Stage` objects as keys. For example, `{HardMacro.Synthesis: "2.1"}` requests
synthesis alongside the default final. `{HardMacro.PnR: "4.0", HardMacro.DftInsertion: "latest"}` requests
two results, even if the layout came directly from RTL without DFT.

With no snapshot or inherited selection, `"latest"` selects the newest
version of **each requested stage** for the exact primary revision and
Conan package ID. An exact version restricts the search to that release.
Vectra reads the published metadata and combines the actual histories.
Every shared stage must identify the same binary. A conflict stops selection.
Pin compatible versions explicitly to resolve it.

For example, if PnR 3.2 used Synth 2.1, requesting PnR 3.2 alone gives
tools access to that netlist. Adding Synth `"latest"` makes a second,
independent request. If the newest synthesis is 2.2, the two requests
conflict. Vectra never substitutes 2.2 into the history of PnR 3.2.

## Read results after a flow change

The current flow defines the inputs for new runs. Published results keep
their original predecessors. Inserting an optimization stage before PnR
leaves existing layouts usable. When a tool requests a typed result,
Vectra checks its [format](stages.md#version-a-result). A major mismatch
stops the tool even if an older release would match.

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

Each tool context reads the local snapshot once, when it first selects a component.
Vectra checks the pinned history against published recipe metadata and fetches
only the requested binaries. A tool can use a layout even if the registry has
lost a predecessor archive. Requesting that predecessor still requires a copy
in the Conan cache or registry. Lock creation, validation and publication
check the availability of the entire selected history in the registry.

### Partial snapshots

If the primary requests only `pnr` and that result is missing,
the snapshot contains just `pnr: null` for its stages. No
synthesis or scan results are selected in anticipation of a future layout.

To pin synthesis while waiting for layout, request both explicitly.

```python
component_results = {"demo-cpu": {HardMacro.Synthesis: "2.1", HardMacro.PnR: "latest"}}
```

If synthesis used DFT insertion, the snapshot includes that input too.

```yaml
stages:
  dft-rtl: demo-cpu-dft-rtl/1.1#abc:123#def
  synth: demo-cpu-synth/2.1#abc:123#def
  pnr: null
```

A tool can already read the selected netlist. Run `stage-lock --update`
when the layout is available. If its history conflicts with a pinned
binary, the command fails and the snapshot stays unchanged.

### Across repositories

Publishing embeds `component_results` and the primary's optional snapshot. Downstream
contexts merge the exact choices inherited through all direct inputs.
Publishing through `ctx.publish(result)` or `run_stage(..., publish=True)`
records each result read through `dependency.result(...)` and all its
predecessors. Inspecting `dependency.selected_stages` leaves this record unchanged.

For example, a snapshot can select both PnR and an independent verification
report. A tool reading PnR records the layout and its synthesis history.
The report stays available in the snapshot. It enters the tool's recorded
inputs only if the tool reads it or an upstream stage already used it.

Without a snapshot, a downstream tool can read an inherited result directly.
For example, if it inherited Synth 2.1, a new PnR based on Synth 2.2 cannot
prevent it from reading Synth 2.1. Asking for PnR or listing all selected
stages resolves the remaining requests. A conflict with an inherited
binary stops that selection.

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
| `stages COMPONENT --selected [--verbose]` | Show the snapshot or live selection, requested versions, default final, predecessors and pending requests. Add `--verbose` for exact binary references and the primary package ID. |
| `stages COMPONENT [--verbose]` | Show versions of requested results and their recorded predecessors. Mark selected versions and optionally show binary references and rejection reasons. |
| `stage-lock` | Create a snapshot of the primary's dependencies or validate the existing one. |
| `stage-lock --update` | Fill compatible `null` entries while preserving all existing pins. |
| `stage-lock --refresh` | Recompute all selections using the current `component_results`. |
| `stage-lock --refresh --component demo-cpu` | Reselect the requested results for one component. |

Run these commands against the primary using `--recipe FILE`. Only that recipe
owns `components.lock`, located beside its `conanfile.py`. The optional `--config`
has no effect on the lock path. Component refresh keeps the exact primary
revision, Conan package ID and all other component selections. It requires all
requested results for that component to be available. Failed updates leave the file untouched.

A missing stage stays unavailable until an explicit update. The regular
`lock` command manages `conan.lock` independently for each recipe.

[Explore the CPU branches](../stub-flow.md#cpu-branches).
