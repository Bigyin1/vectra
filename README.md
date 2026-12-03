# Vectra

Vectra is a Python library for building hardware flows. It resolves stage inputs
at the required revisions, assembles RTL source lists for EDA tools, and
publishes stage outputs for downstream teams.

The RTL package sets the component version and points to a Git commit.
DFT and backend teams can work in separate repositories and publish packages
under the same version. Conan fetches packages and resolves dependencies from
lockfiles. Your flow defines the stages, runs the EDA tools, and selects the
artifacts to pass downstream.

Declare shared dependencies in the component's primary package. Downstream
stages inherit them through `upstream` and declare their own inputs in their
recipes. Technology libraries and compiled memory configurations have their own
primary packages. Import their RTL models through `modules.yml`. Physical views
can be stored on NFS.

```mermaid
flowchart LR
    soft["Soft IP"]
    memory["Compiled SRAM"]
    tech["Technology library"]
    scripts["Private Tcl scripts"]

    subgraph component["Example component · 1.0"]
        rtl["Primary RTL package"] --> dft["DFT-ready RTL"]
        dft --> netlist["Netlist"] --> physical["Backend result · GDS"]
    end

    soft --> rtl
    memory --> rtl
    tech --> rtl
    scripts --> netlist
```

## Build your own flow

1. Define the RTL component in `conanfile.py`. Use `modules.yml` to declare
   modules, source order, and targets for simulation, synthesis, and linting.
2. Declare the outputs of previous stages in `upstream` and add stage-specific
   dependencies such as shared Tcl scripts.
3. Resolve inputs with Vectra in your Python CLI and pass them to the tools.
   For physical linting from the RTL CLI, use the same component graph to
   collect RTL source files alongside Liberty and LEF views.
4. Publish completed stage outputs from CI. Downstream teams retrieve them
   using their declared dependencies and the checked-in `conan.lock`.

Working from this repository requires Python 3.10 or later, uv, and a configured
profile for Conan 2.35. Run `uv sync --frozen` to install the dependencies and
configure a Conan remote for publishing.

- [Organizing a flow with Vectra](docs/flow-design.md)
- [The modules.yml format](docs/modules-yml.md)
- [Experimental stub flow with diagrams](docs/stub-flow.md)
- [Vectra development and verification](docs/development.md)
- [Experimental distributed Nix flow](docs/nix-flow.md)
