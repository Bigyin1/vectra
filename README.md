# Vectra

Vectra is a Python library for building hardware design flows.

**Vectra manages the flow of data between stages.** It builds a dependency
graph from your recipes and gives every stage a consistent way to retrieve
source files, tool scripts and results from earlier stages. On publication,
Vectra uses Conan to store versioned artifacts or record their locations
on shared storage.

**Your flow defines how each stage turns its inputs into artifacts.** For
example, Vectra supplies the RTL sources and libraries for synthesis. Your
flow chooses the synthesis tool, applies constraints, runs the tool and
identifies the resulting netlist for Vectra to publish.

The same flow can use published dependencies in CI and local Git checkouts
during development, whether the recipes live in one repository or several.

[How a flow works](docs/flow-design.md) · [RTL quickstart](docs/rtl/README.md) · [Python API](docs/api/README.md) · [All guides](docs/README.md)

## A component can span several stages

A **component** groups the packages that a flow produces for one design
or data set. Its **primary package** identifies a release and declares
shared dependencies. Some components deliver everything in that one package.
Others have a graph of stages that can publish results independently.

Consider a controller whose RTL, synthesized netlist and layout are all
useful to other projects. They belong to the same component even when
different teams publish them from separate repositories.

```mermaid
---
config: {layout: elk, flowchart: {curve: linear}, elk: {lineHops: arc}}
---
flowchart LR
    rtl["RTL"] --> synth["Synthesis"]
    subgraph be["Physical implementation"]
        place["Placement"] --> cts["CTS"] --> routing["Routing"]
    end
    synth --> place
```

The controller's RTL package plays the primary role. Synthesis produces
a netlist. Physical implementation turns that netlist into a layout through
placement, clock tree synthesis (CTS) and routing. A flow can publish these
steps separately or group them into one place-and-route (PnR) stage.

The flow defines which earlier results each stage accepts and which stage
provides the **final result** for consumers. Here the final result is the
PnR package. A verification stage can use that package and publish a report
without making the report a prerequisite for using the layout.

## Run development tools at any stage

Your flow can connect any number of development tools to a stage. Each tool
can use the same inputs that the stage uses to produce its artifacts.
Developers can run these tools independently, without building the stage
result or publishing a package.

For example, RTL engineers can lint a module or simulate a testbench.
Before starting PnR, a layout engineer can check that the physical
libraries cover every cell in the synthesized netlist. Engineers can use
the resulting diagnostics, waveforms and reports to debug the design locally.

## Choose where the recipes live

Recipes define the stage graph through package references. Each stage has
its own `conanfile.py` and `conan.lock`, either at the root of a Git
repository or in a subdirectory. You can group stages into repositories
without changing their dependencies.

All three layouts below build the same controller. The first directory in
each path is a Git checkout.

| Layout | RTL | Synthesis | PnR |
| --- | --- | --- | --- |
| One shared repository | `controller/rtl/` | `controller/synth/` | `controller/pnr/` |
| Some stages together | `rtl/` | `backend/synth/` | `backend/pnr/` |
| One repository per stage | `rtl/` | `synth/` | `pnr/` |

A repository can also contain recipes for different components. For packages
that track Git sources, Vectra records the repository URL, commit and relative
recipe directory. By default, [`workspace open`](docs/cli.md#workspace-commands)
reuses a checkout for the same URL and commit. It registers only the requested
recipe as editable.

## Use components in a small SoC

A system on chip (SoC) combines the controller with an interrupt router and
an SRAM. The SoC's RTL feeds both simulation and synthesis. Place and
route (PnR) uses the synthesized netlist and physical views from the
controller and SRAM.

```mermaid
---
config: {layout: elk, flowchart: {curve: linear}, elk: {lineHops: arc}}
---
flowchart LR
    subgraph soc["SoC"]
        rtl["RTL"] --> synth["Synthesis"] -->|Netlist| pnr["PnR"]
        rtl --> sim["Simulation"]
    end
    irq["Interrupt router"] -->|RTL| rtl
    ctrl["Controller"] -->|RTL| rtl
    ram["SRAM"] -->|RTL model| rtl
    ctrl -->|LEF and GDS| pnr
    ram -->|LEF and GDS| pnr
```

The SoC's primary recipe declares each component once. Later SoC stages
inherit these dependencies. The controller's RTL package identifies the
entire component, including its later results.

```python
from vectra.api.recipes import RtlRecipe


class System(RtlRecipe):
    name = "demo-system"
    version = "1.0"
    requires_packages = ("controller/1.0", "irq-router/1.0", "sram-256x32/1.0")
```

Here, simulation is a development tool for the SoC RTL stage. It can
run with the controller RTL before the controller layout is ready.
SoC PnR later reads LEF and GDS from the controller's PnR package. The SRAM
supplies both its simulation model and physical views in one package.

Each tool requests the [package type](docs/api/runtime.md#recipecontext)
it needs. Vectra can retrieve a single result without downloading every
package in the graph. Tools receive paths whether the files came from Conan
or live on shared storage such as NFS.

A stage uses `upstream` to select earlier results of the **same component**,
such as the system's own synthesis netlist. It can also declare private
dependencies such as tool scripts.
See [where dependencies belong](docs/flow-design.md#where-dependencies-belong).

## Pin a dependency's stage results with `vectra.lock`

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
| `vectra.lock` | The consuming component's primary recipe | The selected stage binaries for each dependency, tied to its exact primary revision and Conan package ID |

Without a snapshot or an inherited selection, Vectra chooses the newest
compatible final result that satisfies the consuming primary's
`stage_constraints`. Suppose the system team runs `stage-lock` before
PnR 3.3 is published. The command writes this optional `vectra.lock` beside
the system's primary recipe (IDs shortened).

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

Commit the file to keep the system on PnR 3.2 after 3.3 appears.
Publishing the system's primary package embeds the snapshot so downstream
stages in other repositories inherit the same selections.

- If a result was unavailable when locked, its entry is `null`. Run
  `stage-lock --update` to fill gaps while preserving existing selections.
- To move just the controller to PnR 3.3 and Synthesis 2.2, run
  `stage-lock --refresh --component controller` once that branch is the
  newest compatible one. The controller RTL revision, its package ID and
  the other components stay fixed.

To propagate a changed snapshot, publish a new revision of the system's
primary package and update the downstream Conan locks.
[More on stage selection](docs/advanced/selection.md)

## Build a flow in Python

- **Connect development tools.** Use [tool contexts](docs/flow-design.md#share-stage-inputs-with-development-tools)
  to resolve inputs for each tool. When running the stage itself, keep its
  outputs under `.build` or publish them explicitly.
- **Prepare RTL inputs.** [`sources.yaml`](docs/rtl/sources-yaml.md) describes
  file sets and targets. Vectra assembles files, include paths, defines and
  Verilog libraries across dependencies. It can order SystemVerilog packages
  and run an independent [Slang check](docs/rtl/slang.md).
- **Develop across repositories.** Use a [workspace](docs/cli.md#workspace-commands)
  to substitute a checkout for a published dependency. A repository with
  multiple recipes can expose just the one you are editing.
- **Provide a project CLI.** Register [reusable Typer commands](docs/advanced/cli.md)
  for setup, locks, dependency inspection and checks alongside your own tools.

Start with the [flow development guide](docs/advanced/README.md) or
[run the example SoC](docs/advanced/stub-run.md). The example uses Python
stubs for EDA tools and a real local Conan registry for package exchange.
