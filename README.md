# Vectra

Vectra is a Python library for building hardware flows on Conan. It connects
IP, memory and technology releases to the tools that consume them across
repositories and teams. A flow defines its own stages, invokes the EDA tools
and publishes versioned results for downstream users.

## One SoC, several views of each component

Consider an SoC built from a CPU hard macro, soft IP, SRAM and a technology
library. The SoC declares those dependencies once. Simulation uses RTL models.
Physical lint needs Liberty and LEF for the macros. Routing also needs GDS.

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
    subgraph cpu["CPU hard macro"]
        rtl["Primary RTL"] --> synth["Synthesis"] --> route["Route"]
    end
    soft["Soft IP"] --> soc["SoC primary"]
    rtl --> soc
    mem["SRAM"] --> soc
    tech["Technology library"] --> soc
    soc --> sim["SoC simulation"]
    soc --> be["SoC implementation"]
    route -.->|Liberty, LEF, GDS| be
    mem -.->|Liberty, LEF, GDS| be
```

The CPU's physical views come from a Route result built for the selected CPU
revision and configuration. The SRAM supplies its views directly. Vectra
checks that the inputs agree. The SoC can lock the selected CPU implementation
while the CPU team continues publishing new results.

## Start here

- [How a flow works](docs/flow-design.md) explains components, stages and locks.
- [Explore the example SoC](docs/stub-flow.md) or [build your own flow](docs/advanced/README.md).
- [Try the RTL workflow](docs/rtl/README.md) independently, from `sources.yaml` to a Slang check.
- [Browse the documentation](docs/README.md) for configuration, CLI and contributor guides.
