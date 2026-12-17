# Vectra

Vectra is a Python library for building hardware flows. It resolves stage inputs
at the required revisions, assembles RTL source lists for EDA tools, and
publishes stage outputs for downstream teams.

The RTL package sets the component version and points to a Git commit.
A version of a soft IP or hard macro can have multiple RTL recipe revisions.
Each flow defines its own downstream stages and teams. Multiple independently
versioned results can share the same RTL revision and configuration. Use
[stage selection](docs/flow-design.md#selecting-stage-results) to
choose a compatible branch and freeze it in the primary project's `vectra.lock`.
Each recipe keeps its own `conan.lock`.
The primary's full Conan name identifies the component. A flow can name
its packages freely. For example, the stub flow publishes `demo-cpu` and
`demo-cpu-route` and records their relationship in the package metadata.
See [recipe examples](docs/flow-design.md#one-component-across-repositories).

Declare shared dependencies in the component's primary package. Downstream
stages inherit them through `upstream` and declare their own inputs in their
recipes. Technology libraries and compiled memory configurations have their own
primary packages. Their RTL models and physical views can be packaged or
stored on NFS.

```mermaid
---
config:
  layout: elk
  flowchart:
    curve: linear
  elk:
    lineHops: arc
---
flowchart LR
    soft["Soft IP"]
    memory["Compiled SRAM"]
    tech["Technology library"]
    scripts["Private Tcl scripts"]

    subgraph component["Example component · 1.0"]
        rtl["Primary RTL package"] --> dft["DFT-ready RTL"]
        dft --> netlist["Netlist"] --> physical["Backend result · GDS"]
        rtl -.-> netlist
    end

    soft --> rtl
    memory --> rtl
    tech --> rtl
    scripts --> netlist
```

## Build your own flow

1. Define the RTL component in `conanfile.py`. List RTL paths in
   `sources.yaml` and declare tops and defines for the targets that need them.
2. [Define each stage](docs/flow-design.md#implementing-a-stage) with a typed recipe and a `StageContext` implementation.
   Pin every input in `upstream` and add private dependencies such as shared Tcl scripts.
3. Resolve inputs with Vectra in your Python CLI and pass them to the tools.
   By default, Vectra uses PySlang to sort packages within each File Set.
   Run [`slang`](docs/single-unit.md#validate-a-list)
   separately to require a clean PySlang compilation.
   For physical linting from the RTL CLI, use the same component graph to
   collect RTL source files alongside Liberty and LEF views.
4. Publish completed stage outputs from CI. Downstream teams retrieve them
   using their declared dependencies and the checked-in `conan.lock`.

Use Python 3.10 or later, uv, and a configured Conan 2.35 profile.
Run `uv sync --frozen` to install Vectra and its dependencies, including
[PySlang](docs/development.md#local-checks). Configure a Conan remote for publishing.

- [Project plan and architecture](docs/plan.md)
- [Organizing a flow with Vectra](docs/flow-design.md)
- [RTL source lists](docs/sources-yaml.md)
- [RTL compilation modes, ordering and validation](docs/single-unit.md)
- [Vectra CLI commands and options](docs/cli.md)
- [Experimental stub flow with diagrams](docs/stub-flow.md)
- [Vectra development and verification](docs/development.md)
