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

## Packages form the data flow graph

Each node is a Conan package with its own name, version and recipe.
A recipe lists results from earlier stages in `upstream` and other inputs
such as libraries and scripts in `requires`. Both are direct Conan dependencies.
The recipe decides which role each package plays.
A recipe can also declare a `Stage` that turns these inputs into files
and structured metadata. Its result class exposes them as a Python object.

For example, the CPU place and route (PnR) recipe in [Stub Flow](docs/stub-flow.md)
asks for a specific netlist and scan script. The arrows point from a
published input to its consumer.

```mermaid
flowchart LR
    rtl[CPU RTL] --> dft[DFT insertion] --> synth[Synthesis]
    synth --> scan[Scan Tcl] --> pnr[PnR]
    synth --> pnr
    pnr --> sim[DFT simulation]
```

```python
from vectra_stub_flow import HardMacro


class Recipe(HardMacro.GeneratedRecipe):
    name = "demo-cpu-pnr"
    version = "1.0"
    stage = HardMacro.PnR
    upstream = ("demo-cpu-synth/1.0", "demo-cpu-scan-tcl/1.0")
    output_name = "demo-cpu"
```

Tools read these results through `ctx.upstream` and the remaining inputs
through `ctx.dependencies`. Both share one Conan graph and one `conan.lock`.
The flow checks relationships that matter to its tools. For example,
the scan script must depend on the netlist chosen for PnR. A separate
verification package can read the same PnR output and publish a report.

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

A repository can also contain recipes for different designs. For packages
that track Git sources, Vectra records the repository URL, commit and relative
recipe directory. By default, [`workspace open`](docs/cli.md#workspace-commands)
reuses a checkout for the same URL and commit. It registers only the requested
recipe as editable.

## Use packages in a small SoC

A project can use CPU RTL for simulation and CPU physical views for synthesis
and PnR. Each recipe declares exactly the inputs it needs. Physical lint
can opt into the CPU layout through the RTL recipe's `dev_requires`.
That edge stays local to the development command.

```mermaid
flowchart LR
    cpu[CPU RTL] --> rtl
    irq[Interrupt router] --> rtl
    ram[SRAM] --> rtl
    subgraph SoC
        rtl[RTL] --> dft[DFT insertion] --> synth[Synthesis] --> pnr[PnR]
        rtl --> lint[Physical lint]
    end
    layout[CPU PnR] --> synth
    layout --> pnr
    layout -. dev .-> lint
    ram --> pnr
    tech[Technology library] --> pnr
```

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
