# Vectra class diagrams

[Flow development](README.md) · [Recipe bases](../flow-design.md#choose-a-recipe) · [SoC example](../stub-flow.md)

A **stage** declares the input contracts and result type. A **recipe** selects providers and versions. A **context** resolves
inputs for a tool. A **package wrapper** gives consumers typed access to
the published files.

Hollow triangles point to base classes. Labeled arrows show how objects
use each other. The diagrams use selected classes from the stub flow.

## Recipes

In the [Vectra recipe hierarchy](../flow-design.md#choose-a-recipe),
`ComponentRecipe` is a stage recipe with the primary role. The stub flow
uses `RtlRecipe` for design RTL and compiled memories. A technology library
uses `RtlModelsRecipe` to contribute models to RTL tools. Its DFT and backend recipes share `ToolRecipe`.

```mermaid
classDiagram
    direction LR
    StageRecipe <|-- ComponentRecipe
    ComponentRecipe <|-- RtlModelsRecipe
    RtlRecipe <|-- PrimaryRecipe
    RtlModelsRecipe <|-- RtlRecipe
    RtlModelsRecipe <|-- PhysicalComponentRecipe
    RtlRecipe <|-- CompiledMemoryRecipe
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
other components through the [`components` mapping](../api/runtime.md#recipecontext).
[`RtlContext`](../../addons/rtl/src/vectra_rtl/context.py) prepares RTL tool inputs.
[`StageContext`](../../src/vectra/api/runtime/stage.py) runs and publishes either role.
Downstream stages also resolve earlier results of the current component.

```mermaid
classDiagram
    direction TB
    StageContext <|-- RtlContext
    RecipeContext <|-- StageContext
    StageContext <|-- StubContext
    StubContext <|-- DftInsertionContext
    StubContext <|-- SynthesisContext
    StubContext <|-- PnRContext
    RecipeContext : components
    RtlContext : sources()
    RtlContext : testbench_sources()
    StageContext : upstream
    StageContext : private
    StageContext : is_primary
    StageContext : run()
    StageContext : publish()
    StubContext : physical
    StubContext : tcl_scripts
```

`catalog.context(recipe)` builds the context declared by the flow.
`StageContext` separates direct predecessors in `upstream` from the stage's
own script packages in `private`. The primary determines `components`.
An RTL primary also exposes macro dependencies reached through soft IP.

The stub flow adds shared tool inputs in [`StubContext`](../../examples/stub-flow/src/vectra_stub_flow/common/stage.py).
The stage passes its context to the transformation function. A flow can also extend `StageContext`
directly, as in the [minimal stage example](stages.md#define-the-recipe-and-tool).

## Package wrappers

Both [`RtlPackage`](../../addons/rtl/src/vectra_rtl/packages.py) and
[`StagePackage`](../../src/vectra/api/runtime/outputs.py) wrap a
[`Record`](../../src/vectra/api/records.py) from the catalog.
The stub flow specializes each wrapper according to where the files come from.

```mermaid
classDiagram
    direction LR
    Package --> Record : wraps
    Package <|-- RtlPackage
    Package <|-- StagePackage
    PhysicalLayout <|.. CompiledMemoryPackage
    PhysicalLayout <|.. BackendResultPackage
    Package <|-- _PhysicalPackage
    RtlPackage <|-- CompiledMemoryPackage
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

The SoC primary declares which CPU results to use. Its tools can ask for
the published layout by stage name or request all matching packages by type.

```mermaid
classDiagram
    direction LR
    ComponentRecipe : component_results
    ComponentRecipe : lock_components()
    RecipeContext --> ComponentRecipe : primary
    Catalog ..> RecipeContext : context()
    RecipeContext --> Components : components
    Components --> Component : by package name
    Components ..> Package : all()
    Component ..> Package : result()
    StageContext --|> RecipeContext
    StageContext ..> Record : publish()
```

The primary saves selections in `components.lock`. A downstream stage records
the actual inputs it used. See [the API](../api/stages.md) and
[selection rules](selection.md) for pending results and updates.
