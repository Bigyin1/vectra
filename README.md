# Vectra

Vectra is a Python library for building hardware flows on Conan. It connects
IP, memory and technology releases to the tools that consume them across
repositories and teams. A flow defines its own stages, invokes the EDA tools
and publishes versioned results for downstream users.

## How one hard macro uses another

Consider an SoC built from a CPU hard macro, soft IP, SRAM and a technology
library. The SoC declares the CPU once. Simulation uses its RTL. SoC synthesis
reads Liberty and LEF from the CPU's Route result. SoC routing also uses the
CPU's GDS from that same result.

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
    soc --> be["SoC synthesis"] --> layout["SoC routing"]
    route -.->|Liberty and LEF| be
    route -.->|GDS| layout
```

A stage can [request results from another component](docs/advanced/component-inputs.md)
by package type. Vectra checks that they belong to the selected revision,
configuration and implementation. The SoC can lock that implementation
while the CPU team continues publishing new results.

## Start here

- [How a flow works](docs/flow-design.md) explains components, stages and locks.
- [Explore the example SoC](docs/stub-flow.md) or [build your own flow](docs/advanced/README.md).
- [Try the RTL workflow](docs/rtl/README.md) independently, from `sources.yaml` to a Slang check.
- [Browse the documentation](docs/README.md) for configuration, CLI and contributor guides.
