# Vectra class diagrams

[Flow development](README.md) · [Recipe bases](../flow-design.md#choose-a-recipe) · [SoC example](../stub-flow.md)

A **recipe** declares the inputs and result type. A **context** resolves
inputs for a tool. A **package wrapper** gives consumers typed access to
the published files.

Hollow triangles point to base classes. Labeled arrows show how objects
use each other. The diagrams use selected classes from the stub flow.

## Recipes

The [Vectra recipe hierarchy](../flow-design.md#choose-a-recipe) gives
the flow separate bases for a component and its stages. The stub flow
extends `RtlRecipe` for components that supply HDL, including memories and
technology libraries. Its DFT and backend recipes share `ToolRecipe`.

```mermaid
classDiagram
    direction LR
    RtlRecipe <|-- PrimaryRecipe
    RtlRecipe <|-- PhysicalComponentRecipe
    PhysicalComponentRecipe <|-- CompiledMemoryRecipe
    PhysicalComponentRecipe <|-- TechnologyLibraryRecipe
    StageRecipe <|-- ToolRecipe
    ToolRecipe <|-- DftInsertionRecipe
    ToolRecipe <|-- SynthesisRecipe
    ToolRecipe <|-- RouteRecipe
```

`HardMacro` is a Python namespace. The [SoC primary](../../examples/stub-flow/projects/soc/rtl/conanfile.py)
inherits `HardMacro.PrimaryRecipe`. Its [implementation recipe](../../examples/stub-flow/projects/soc/backend/route/conanfile.py)
inherits `HardMacro.RouteRecipe`. The [flow](../../examples/stub-flow/src/vectra_stub_flow/hard_macro/recipes.py)
declares which inputs the implementation stage accepts. The project selects their versions.

## Tool contexts

[`RecipeContext`](../../src/vectra/api/runtime/context.py) provides access to
other components through `dependencies()`.
[`RtlContext`](../../src/vectra/api/runtime/rtl.py) prepares RTL tool inputs.
[`StageContext`](../../src/vectra/api/runtime/stage.py) also resolves
earlier stages of the current component and validates tool outputs.

```mermaid
classDiagram
    direction TB
    RecipeContext <|-- RtlContext
    RecipeContext <|-- StageContext
    StageContext <|-- StubStage
    StubStage <|-- DftInsertionStage
    StubStage <|-- SynthesisStage
    StubStage <|-- RouteStage
    RecipeContext : dependencies()
    RecipeContext : stage_plan
    RtlContext : sources()
    RtlContext : testbench_sources()
    StageContext : upstream_package()
    StageContext : execute()
    StageContext : run()
    StubStage : physical
    StubStage : tcl_scripts
```

`StageContext` uses the primary's part of the stage graph for `dependencies()`.
A stage's private packages are available separately in `stage_dependencies`.
An RTL primary also exposes macro dependencies reached through soft IP.

The stub flow adds shared tool inputs in [`StubStage`](../../examples/stub-flow/src/vectra_stub_flow/common/stage.py).
Each concrete stage implements `run()`. A flow can also extend `StageContext`
directly, as in the [minimal stage example](stages.md#define-the-recipe-and-tool).

## Package wrappers

Both [`RtlPackage`](../../src/vectra/api/rtl/package.py) and
[`StagePackage`](../../src/vectra/api/runtime/outputs.py) wrap a
[`Record`](../../src/vectra/api/records.py) from the catalog.
The stub flow specializes each wrapper according to where the files come from.

```mermaid
classDiagram
    direction LR
    RtlPackage --> Record : wraps
    StagePackage --> Record : wraps
    RtlPackage <|-- _PhysicalPackage
    _PhysicalPackage <|-- TechnologyLibrary
    _PhysicalPackage <|-- CompiledMemoryPackage
    StagePackage <|-- NetlistPackage
    StagePackage <|-- BackendResultPackage
    StagePackage <|-- DftRtlPackage
```

In the [SoC implementation example](component-inputs.md), `CompiledMemoryPackage`
exposes GDS from an SRAM primary. `BackendResultPackage` exposes GDS from
the CPU implementation. The stage can read `package.gds` from either wrapper.

## How the implementation stage connects the classes

The [PnR stage](../../examples/stub-flow/src/vectra_stub_flow/be/stages.py)
sets `RouteStage.recipe` to `RouteRecipe`. That recipe names two required input
types and one result type. `BackendResultPackage.stage` supplies the stage key.

```mermaid
classDiagram
    direction LR
    RouteStage --> RouteRecipe : recipe
    RouteRecipe --> SynthesisRecipe : inputs
    RouteRecipe --> ScanTclRecipe : inputs
    SynthesisRecipe --> NetlistPackage : result
    ScanTclRecipe --> ScanTclPackage : result
    RouteRecipe --> BackendResultPackage : result
```

`RouteStage.run()` returns paths keyed by output role. With publication
enabled, `run_stage()` publishes those files and returns a `Record`.
A consumer wraps that record in `BackendResultPackage` to read the routed
netlist, Liberty, LEF or GDS. See the [stage guide](stages.md) for the API.

## Selecting a dependency implementation

When the SoC implementation stage requests the CPU result, its context
uses a [`StagePlan`](../api/stages.md#stageplan).
Each `ComponentStages` instance describes the possible stages of one dependency.

```mermaid
classDiagram
    direction TB
    RecipeContext --> StagePlan : stage_plan
    StagePlan --> ComponentStages : components
    StagePlan ..> Catalog : selects through
    Catalog ..> StageResolver : creates per request
    StagePlan ..> StagePins : resolve_component()
    StagePlan ..> StageLock : freeze()
    StageLock --> LockedStages : components
    LockedStages ..> StagePins : pins()
```

`StagePins` identifies the selected binaries for one component. A `StageLock`
can cover several components. Each `LockedStages` entry can also mark
unavailable results as pending. See [stage selection](selection.md) for how
the primary saves and updates `vectra.lock`.
