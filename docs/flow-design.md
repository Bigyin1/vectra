# How a flow works

[Documentation](README.md) · [Example SoC](stub-flow.md#soc-dependencies)

A **flow** is a Python application that defines the stages of a hardware
design project and implements the transformation at each stage. Vectra
connects those stages using the dependencies declared in their recipes.

Consider a synthesis stage that produces a netlist.

1. Vectra resolves the recipe's dependencies. The [stage context](api/runtime.md#stagecontext)
   gives the tool access to RTL sources, libraries and synthesis scripts.
2. The flow's [`run()` method](advanced/stages.md) selects the files, invokes
   the synthesizer with the project's constraints and returns the netlist
   path under its declared output role.
3. Vectra validates the output paths. If publication was requested, Vectra
   publishes a versioned Conan package with the artifacts or their paths on
   shared storage. A later stage can request the netlist by its role.

## Components and stages

The **primary** role belongs to the package that identifies a component
release and declares shared dependencies. A flow chooses the name of the
stage producing it, such as RTL generation or model compilation.
The primary can be the only package. For example, a verification team can
publish a set of test vectors that other tools consume directly.

A flow can also define a graph of stages. Each stage declares which earlier
results it accepts and which output roles it provides. The project's recipe
binds those inputs to versions.

## Share stage inputs with development tools

A flow can expose several commands for the same recipe. Each command creates
a [tool context](api/runtime.md) and selects the inputs it needs. A local
check needs no separate stage recipe or output package.

- At RTL, the [lint and simulation commands](../examples/stub-flow/src/vectra_stub_flow/rtl/checks.py)
  use `RtlContext`. Lint requests a module's sources and simulation requests
  testbench inputs. Each can select its own target.
- For a downstream stage, call `MyStage.from_recipe(catalog, recipe)` to
  access the same upstream results, component dependencies and private
  packages available to `run()`. The [stub flow's input check](../examples/stub-flow/src/vectra_stub_flow/common/cli.py)
  uses this context to report the inputs without running the stage.

## Where dependencies belong

The location of a requirement determines who sees it.

| Input | Declare it in | Access it from a tool |
| --- | --- | --- |
| Another component shared across stages | Primary recipe's `requires_packages` | `context.dependencies(PackageType)` for a matching typed result |
| An earlier result of the same component | Stage recipe's `upstream` | `context.upstream_package(PackageType)` |
| A private dependency such as a tool script | Stage recipe's `requires_packages` | `context.stage_dependencies` |

For example, a flow can group placement, clock tree synthesis (CTS) and
routing into a single physical implementation stage called PnR. For system
PnR, the system's synthesis netlist comes from `upstream`. The controller
layout comes from a dependency declared on the system primary. A script
used only by PnR belongs to its private inputs.

The [SoC example](stub-flow.md#soc-dependencies) follows these three kinds
of inputs through a concrete project. See [using other components](advanced/component-inputs.md)
for the Python calls and [selection](advanced/selection.md) for how a tool
gets the netlist that produced a specific layout.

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
