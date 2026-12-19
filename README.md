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

The core package, `vectra`, provides recipes, dependency resolution and stage
execution. The optional [`vectra-rtl` add-on](addons/rtl/README.md) provides
RTL packages, source lists and Slang checks. Flows that only exchange other
artifacts can install the core on its own.

The same flow can use published dependencies in CI and local Git checkouts
during development, whether the recipes live in one repository or several.

[How a flow works](docs/flow-design.md) · [RTL quickstart](docs/rtl/README.md) · [Python API](docs/api/README.md) · [All guides](docs/README.md)

## A component is a data flow graph

A **component** represents one design or data set as a graph of stages.
Each **stage** transforms inputs into **artifacts**, such as a netlist,
a layout or a report. A stage can publish its artifacts as a versioned
package for other stages or components to use.

A **recipe** is a Python declaration in `conanfile.py` that describes a
package and its dependencies. The flow defines the available stages, the
inputs each accepts and the results it produces. The project's recipes
connect them by selecting specific input packages and versions.

The **primary package** serves as the component's descriptor. It identifies
a release and declares which other components it depends on. In this example,
the controller's RTL package plays that role.

![Controller stages from RTL through DFT insertion and synthesis to PnR, with an FPGA build and separate checks of RTL, netlist and layout.](docs/images/controller.svg)

The controller illustrates three kinds of **dependencies**.

- **Other components.** The controller's primary recipe lists the primary
  packages of the bus interface, SRAM and technology library in
  `requires_packages`. Synthesis and place and route (PnR) can both use
  the same technology library.
- **An earlier stage of the same component.** The PnR recipe selects a
  synthesis result through `upstream`. That result supplies the netlist.
- **Private dependencies of the stage code.** The synthesis recipe lists
  a package of Tcl scripts in `requires_packages`. The PnR recipe declares
  its own Python script package and uses the netlist without inheriting
  the Tcl scripts.

A component can consist of just its primary package. For components with
more stages, each consumer names the results it needs. One consumer might
request only a netlist. Another might request the layout and an FPGA
bitstream. Each published result identifies the exact earlier results that
produced it. Here PnR combines placement, clock tree synthesis and routing.

### Branches within a component

Any stage result can feed several branches. Each branch can have its own
sequence of stages, tools and published artifacts. In the controller above,
the original RTL feeds design for test (DFT) insertion, an FPGA build and
RTL verification. Synthesis uses the RTL with test logic added. The
synthesized netlist feeds both PnR and netlist verification. Physical
verification checks the layout produced by PnR.

Each verification stage produces its own report. By default, a project
can select the published PnR result while the FPGA build and verification
[branches](docs/flow-design.md#add-a-branch-to-a-component) are still running.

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

Each stage has its own `conanfile.py` and `conan.lock`, either at the root
of a Git repository or in a subdirectory. You can group stages into
repositories without changing their dependencies.

The table shows three ways to organize the controller's main path. The
first directory in each path is a Git checkout.

| Layout | RTL | DFT insertion | Synthesis | PnR |
| --- | --- | --- | --- | --- |
| One shared repository | `controller/rtl/` | `controller/dft/` | `controller/synth/` | `controller/pnr/` |
| Some stages together | `rtl/` | `dft/` | `backend/synth/` | `backend/pnr/` |
| One repository per stage | `rtl/` | `dft/` | `synth/` | `pnr/` |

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
from vectra_rtl.recipes import RtlRecipe
from vectra_stub_flow import HardMacro


class System(RtlRecipe):
    name = "demo-system"
    version = "1.0"
    requires_packages = ("controller/1.0", "irq-router/1.0", "sram-256x32/1.0")
    component_results = {"controller": {HardMacro.PnR: "latest"}}
```

`component_results` requests the latest controller layout for this release.
A project can also pin an exact version such as `"3.2"`. Dependencies used
only through their primary packages need no entry. A team can publish a new
stage against an existing controller release without editing or republishing
the controller primary.

Here, simulation is a development tool for the SoC RTL stage. It can
run with the controller RTL before the controller layout is ready.
SoC PnR later reads LEF and GDS from the controller's PnR package. The SRAM
supplies both its simulation model and physical views in one package.

Each tool requests the [package type](docs/api/runtime.md#recipecontext)
it needs. Vectra can retrieve a single result without downloading every
package in the graph. Tools receive paths whether the files came from Conan
or live on shared storage such as NFS.

See [where dependencies belong](docs/flow-design.md#where-dependencies-belong)
and [how to pin stage results](docs/advanced/selection.md#pin-stage-results-with-componentslock).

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
