# How a flow works

[Documentation](README.md) · [Example SoC](stub-flow.md#soc-dependencies)

A **flow** is a Python application that runs hardware tools. Vectra resolves
the packages those tools consume and publishes their results through Conan.
Teams can keep their recipes together or in separate repositories.

## Components and stages

A **component** has one **primary package** that identifies its release and
declares shared dependencies. A **stage** consumes earlier results from that
component and can publish its own versioned result. The flow defines which stages
exist and which earlier results they accept.

Consider the [example SoC recipe](../examples/stub-flow/projects/soc/rtl/conanfile.py).
It declares the CPU, soft IP, memories and technology library once.

```python
from vectra_stub_flow import HardMacro


class Recipe(HardMacro.PrimaryRecipe):
    name = "demo-soc"
    version = "1.0"
    requires_packages = (
        "demo-cpu/1.0",
        "stdlib/1.0",
        "irq-router/1.0",
        "sram-256x32/1.0",
        "sram-512x64/1.0",
        "techlib/1.0",
    )
```

Each tool asks for the views it needs from the same graph.

| SoC operation | CPU hard macro | Compiled SRAM | Technology library |
| --- | --- | --- | --- |
| Simulation | CPU RTL | Memory model | Cell models |
| Synthesis | Liberty and LEF from CPU Route | Liberty and LEF | Liberty and LEF |
| Routing | Same CPU Route result, including GDS | Liberty, LEF and GDS | Liberty, LEF and GDS |

The CPU can have multiple Route results for one RTL release. Vectra
[selects a compatible implementation](advanced/selection.md) and checks its
history against the CPU revision and Conan package ID. Each SRAM supplies its
physical views from its primary, so the SoC can use it without a routing stage
for that memory. Soft IP contributes RTL directly.

## Where dependencies belong

- **Shared components** go in the primary's `requires_packages`, as above.
- **Earlier results of this component** go in a stage recipe's `upstream`.
  For example, [SoC Route](../examples/stub-flow/projects/soc/backend/route/conanfile.py)
  consumes SoC synthesis and scan Tcl. It inherits the SoC dependencies.
- **Private inputs** such as scripts used by the backend go in that stage's
  `requires_packages`.

SoC Route reads its own netlist through `upstream_package(NetlistPackage)`.
It gets the CPU layout through `dependencies(BackendResultPackage)`.
See [how stages use other components](advanced/component-inputs.md) for
both calls and how to reuse those packages in local tools.

## Choose a recipe

In this class diagram the hollow triangle points to the base class.
`ComponentRecipe` and `StageRecipe` are siblings. An RTL primary specializes
`ComponentRecipe`.

```mermaid
classDiagram
    direction TB
    PackageRecipe <|-- ComponentRecipe
    PackageRecipe <|-- StageRecipe
    ComponentRecipe <|-- RtlRecipe
    PackageRecipe : requires_packages
    PackageRecipe : publish()
    ComponentRecipe : stage_constraints
    ComponentRecipe : stage_recipes()
    RtlRecipe : source_variables_hook()
    StageRecipe : inputs
    StageRecipe : upstream
    StageRecipe : result
```

| Recipe base | Use |
| --- | --- |
| `PackageRecipe` | Standalone resources such as shared Tcl scripts |
| `ComponentRecipe` | A primary package that owns dependency constraints and an optional `vectra.lock` |
| `RtlRecipe` | A primary with `sources.yaml` and RTL inputs, soft IP by default |
| `StageRecipe` | A result of a specific stage of one component |

The primary's full Conan name identifies the component. Names such as
`fifo`, `demo-cpu` and `acme.ip.cpu` work the same way. A repository can
contain several recipes, each in its own directory.

A primary can hold any kind of component data. A Git-backed `RtlRecipe`
records the source commit. An [RTL-only project](rtl/README.md) needs just
that recipe. See the [class diagrams](advanced/object-model.md) for
how a flow extends these bases and connects them to tools and results.

## What to check in

| File | Purpose | Where |
| --- | --- | --- |
| `conanfile.py` | Package identity and dependencies | Each recipe directory |
| `conan.lock` | Resolved dependency recipe revisions | Beside each recipe used in CI |
| [`sources.yaml`](rtl/sources-yaml.md) | File Sets and targets | RTL projects |
| [`vectra.yaml`](configuration.md) | Optional run settings | Project root |
| [`vectra.lock`](advanced/selection.md) | Optional snapshot of selected stage results of dependencies | Consuming primary only |

After changing requirements, run the flow's [`lock` command](cli.md#recipe-commands).
Developers can substitute a local checkout through a [workspace](cli.md#workspace-commands).
CI can publish the package once the flow's own checks pass.
