# Vectra class diagrams

[Flow development](README.md) · [Recipe bases](../flow-design.md#choose-a-recipe) · [SoC example](../stub-flow.md)

A **stage** declares the input contracts and result type. A **recipe** selects providers and versions. A **context** resolves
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
    ToolRecipe <|-- PnRRecipe
    ToolRecipe <|-- PnRWithScanRecipe
```

`HardMacro` is a Python namespace. The [SoC primary](../../examples/stub-flow/projects/soc/rtl/conanfile.py)
inherits `HardMacro.PrimaryRecipe`. Its [PnR recipe](../../examples/stub-flow/projects/soc/backend/pnr-with-scan/conanfile.py)
inherits `HardMacro.PnRWithScanRecipe`. The [flow](../../examples/stub-flow/src/vectra_stub_flow/hard_macro/recipes.py)
declares which inputs the PnR stage accepts. The project selects their versions.

## Tool contexts

[`RecipeContext`](../../src/vectra/api/runtime/context.py) provides access to
other components through `dependencies()`.
[`RtlContext`](../../src/vectra/api/runtime/rtl.py) prepares RTL tool inputs.
[`StageContext`](../../src/vectra/api/runtime/stage.py) also resolves
earlier stages of the current component.

```mermaid
classDiagram
    direction TB
    RecipeContext <|-- RtlContext
    RecipeContext <|-- StageContext
    StageContext <|-- StubContext
    StubContext <|-- DftInsertionContext
    StubContext <|-- SynthesisContext
    StubContext <|-- PnRContext
    RecipeContext : dependencies()
    RecipeContext : stage_plan
    RtlContext : sources()
    RtlContext : testbench_sources()
    StageContext : input()
    StubContext : physical
    StubContext : tcl_scripts
```

`StageContext` uses the primary's part of the stage graph for `dependencies()`.
A stage's private packages are available separately in `stage_dependencies`.
An RTL primary also exposes macro dependencies reached through soft IP.

The stub flow adds shared tool inputs in [`StubContext`](../../examples/stub-flow/src/vectra_stub_flow/common/stage.py).
The stage passes its context to the transformation function. A flow can also extend `StageContext`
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
    BackendResultPackage <|-- BackendResultPackageWithScan
    SynthesizableRtl <|.. DesignRtlPackage
    SynthesizableRtl <|.. DftRtlPackage
```

In the [SoC PnR example](component-inputs.md), `CompiledMemoryPackage`
exposes GDS from an SRAM primary. `BackendResultPackage` exposes GDS from
the CPU PnR package. The stage can read `package.gds` from either wrapper.

## How the PnR stage connects the classes

The [backend declarations](../../examples/stub-flow/src/vectra_stub_flow/be/stages.py)
share a context and have different input and output contracts.

```mermaid
classDiagram
    direction LR
    PnRRecipe --> PnR : definition
    PnRWithScanRecipe --> PnRWithScan : definition
    PnR --> NetlistPackage : input
    PnRWithScan --> NetlistPackage : input
    PnRWithScan --> ScanTclPackage : input
    PnR --> BackendResultPackage : result
    PnRWithScan --> BackendResultPackageWithScan : result
    BackendResultPackage <|-- BackendResultPackageWithScan
    DftSimulation --> BackendResultPackageWithScan : input
```

A tool requesting `BackendResultPackage` receives the concrete result of
the selected branch. DFT simulation requires the subtype with ATPG data.
See the [stage guide](stages.md) for the API.

## Selecting stage results for a dependency

When the SoC PnR stage requests the CPU result, its context
uses a [`StagePlan`](../api/stages.md#stageplan).
Each `ComponentStages` instance lists the requested results and package names for one dependency.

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
the primary saves and updates `components.lock`.
