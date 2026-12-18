# Vectra

Vectra is a Python library for building hardware design flows across Git
repositories. It uses Conan to resolve dependencies and publish versioned
packages. Your flow defines the tools, the stages that connect them and the
files each stage produces.

A team can use Vectra to prepare inputs for one simulator or to coordinate
several teams working on the same design. The same project can run against
published dependencies in CI and local checkouts during development.

[How a flow works](docs/flow-design.md) · [RTL quickstart](docs/rtl/README.md) · [Python API](docs/api/README.md) · [All guides](docs/README.md)

## Describe a component once

A component starts with a **primary package**. Its recipe identifies a release
and declares the dependencies shared by its tools. For some components the
primary already contains everything a consumer needs. For others, the flow
defines additional stages that turn earlier results into new packages.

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

Here the RTL package plays the primary role. Another flow could start
with a specification or a generated data set.

In this flow, synthesis produces a netlist.
Physical implementation turns that netlist into a layout through placement,
clock tree synthesis (CTS) and routing. A flow can publish these steps
separately or group them into one place-and-route (PnR) stage.

Each published stage has its own `conanfile.py`. Stages can share a repository
or live in separate repositories. The flow declares which inputs a stage
accepts. The project chooses versions and can add private dependencies such
as tool scripts.

## Choose inputs for each tool

Suppose a system depends on a controller. The system declares the controller
once, even when two tools need different files from it.

```mermaid
---
config: {layout: elk, flowchart: {curve: linear}, elk: {lineHops: arc}}
---
flowchart LR
    subgraph controller["Controller packages"]
        rtl["RTL"]
        layout["PnR result"]
    end
    rtl -->|Sources| sim["System simulation"]
    layout -->|LEF and GDS| pnr["System PnR"]
```

Each tool requests a package by its Python type. System simulation can
start as soon as the controller RTL is available. System PnR reads the
controller's physical views from its PnR package. Both tools receive paths,
whether the files came from Conan or live on shared storage such as NFS.

## Reproduce a set of stage results

A team can change a synthesis script and publish a new netlist without
changing the RTL. Running PnR again produces a second branch of results
for the same release.

```mermaid
---
config: {layout: elk, flowchart: {curve: linear}, elk: {lineHops: arc}}
---
flowchart LR
    rtl["RTL 1.0"] --> a["Synthesis 2.1"] --> b["PnR 3.2"]
    rtl --> c["Synthesis 2.2"] --> d["PnR 3.3"]
```

Each published result records which inputs produced it. If a consumer
selects PnR 3.2, a request for the corresponding netlist returns Synthesis 2.1,
even after 2.2 becomes available. Vectra checks this stage history against
the primary revision and Conan package ID.

- **`conan.lock`** pins dependency recipe revisions for each recipe.
- **`vectra.lock`** optionally records the selected stage results of dependencies
  on the consuming primary. Without a snapshot, Vectra selects the newest
  compatible final result under the project's constraints.

[Selecting stage results](docs/advanced/selection.md) covers partial releases
and updating a single dependency.

## Build a flow in Python

- **Run tools locally.** [Tool contexts](docs/api/runtime.md) resolve inputs
  and validate outputs. Keep results under `.build` or publish them explicitly.
  Local checks can use the same inputs without producing a package.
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
