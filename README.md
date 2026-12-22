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
execution. Flows can install just the core or combine [Python extensions](docs/api/extensions.md).
For example, `vectra-rtl` prepares source lists, `vectra-physical` selects
timing libraries, and `vectra-dft` checks scan inputs. `vectra-cells` combines
RTL and physical interfaces in recipes for memories and technology libraries.

A standalone [synthesis recipe](docs/api/extensions.md#use-synthesis-without-a-flow)
can run with the default context. A team can share the same tool and add
its own naming, pinning and CLI conventions through a Python flow.

The [Aegis FPGA example](examples/aegis-flow/README.md) generates SystemVerilog
from Dart with ROHD and publishes it as a Conan binary. Its downstream tools
use the packaged RTL without a source checkout.

The same flow can use published dependencies in CI and local Git checkouts
during development, whether the recipes live in one repository or several.

[How a flow works](docs/flow-design.md) · [RTL quickstart](docs/rtl/README.md) · [Python API](docs/api/README.md) · [All guides](docs/README.md)

## Packages form the data flow graph

Each node is a Conan package with its own name, version and recipe.
The flow decides which inputs are needed to build a result, which its
consumers also need and which are only for development. For example, an
RTL package usually needs its RTL dependencies whenever it is compiled.
A finished layout can be consumed without the synthesis tools or scripts.
The flow's base recipe can declare a transformation, a context for its tools
and a result class. Consumers can define [their own reader](docs/api/runtime.md#consumer-defined-readers)
for the published format. For example, an RTL tool can read just LEF and
Liberty from a layout package.

The checked-in `conanfile.py` works with native Conan commands. During
[publication](docs/api/recipes.md#working-and-published-recipes), Vectra
generates a standalone recipe so a consumer can install the result without
the producer's Python flow.

The CPU place and route (PnR) recipe in [Stub Flow](docs/stub-flow.md)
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
from vectra_stub_flow.inputs import Netlist, ScanTcl


class Recipe(HardMacro.PnRRecipe):
    name = "demo-cpu--pnr"
    version = "1.0"
    inputs = (Netlist.own("1.0"), ScanTcl.own("1.0"))
    output_name = "demo-cpu"
```

Stub Flow expands `Netlist.own("1.0")` to `demo-cpu--synth/1.0` using the
component name from the recipe. Each input has its own version.

The PnR context exposes `ctx.netlist` and `ctx.scan`. Both come from
the same `conan.lock`. Publishing PnR records the exact build inputs in
its metadata. Consumers get the runtime inputs. A flow can also
[carry a version constraint](docs/api/recipes.md#shared-constraints) through
successive `build` inputs with `inherit_pins=True`. Stub Flow sets this for
earlier stages of the same design. Its `component--stage` naming convention
lives in the flow. Other flows can choose their own names and rules.
All RTL models used in a shared simulation follow one Conan runtime graph.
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
and PnR. Each recipe declares exactly the inputs it needs. The RTL recipe
can pair the two views for physical lint with
`Macro("demo-cpu", rtl="1.0", pnr="1.0")`.
The SoC pins that CPU layout for its own downstream stages. Vectra
checks the selection across `demo-soc--` stages connected by build inputs.
Other designs can choose a different CPU layout. Use
`rtl.source("demo-cpu--rtl/1.0")` to develop RTL before selecting a layout.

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

## Share data across flows

One Conan package can supply several independently versioned interfaces.
A memory package can supply RTL models for simulation, timing data for
synthesis and layout files for physical design. All three share a single
Conan selection. A tool can read one format or compose several in a
[`Package` subclass](docs/api/runtime.md#consumer-defined-readers). A generic
`Package` gives access to the selected revision, files and available formats.

The producer publishes file mappings and JSON data. Consumers supply the
Python code that reads them. An extension can combine data across a whole
dependency graph. For example, `vectra_rtl.rtl.sources(ctx, target="sim")`
selects targets and assembles one source list using the existing resolution.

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
