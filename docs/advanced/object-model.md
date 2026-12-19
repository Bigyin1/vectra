# Vectra class diagrams

[Flow development](README.md) · [Recipe bases](../flow-design.md#choose-a-recipe) · [SoC example](../stub-flow.md)

A **stage** declares its context, transformation and result type. A **recipe** selects providers and versions. A **context** resolves
inputs for a tool. A **package wrapper** gives consumers typed access to
the published files.

Hollow triangles point to base classes. Labeled arrows show how objects
use each other. The diagrams use selected classes from the stub flow.

## Recipes

A [component declaration](../api/recipes.md#component) connects two endpoints.
The [stub flow](../../examples/stub-flow/src/vectra_stub_flow/hard_macro/recipes.py)
binds both recipe bases to the same `HardMacro.component`. The [SoC primary](../../examples/stub-flow/projects/soc/rtl/conanfile.py)
inherits `HardMacro.RtlRecipe`, which defaults to RTL. Its [PnR recipe](../../examples/stub-flow/projects/soc/backend/pnr/conanfile.py)
inherits `HardMacro.StageRecipe` and sets `stage = HardMacro.PnR`.

```mermaid
classDiagram
    direction LR
    class MacroRTL["HardMacro.RtlRecipe"]
    class MacroStage["HardMacro.StageRecipe"]
    PackageRecipe <|-- StageRecipe
    StageRecipe <|-- RtlModelsRecipe
    RtlModelsRecipe <|-- RtlRecipe
    RtlRecipe <|-- MacroRTL
    StageRecipe <|-- MacroStage
    MacroRTL --> Component : component_type
    MacroStage --> Component : component_type
    Component --> RTL : primary
    Component --> PnR : final
```

A technology library can inherit `RtlModelsRecipe` to expose HDL alongside
its own physical data. Both a technology library and a compiled memory
can use their primary as the default result.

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
The mapping includes components reached through other components.

The stub flow adds shared tool inputs in [`StubContext`](../../examples/stub-flow/src/vectra_stub_flow/common/stage.py).
The stage passes its context to the transformation function. A flow can also extend `StageContext`
directly, as in the [minimal stage example](stages.md#define-the-recipe-and-tool).

## Package wrappers

[`Package`](../../src/vectra/api/package.py) wraps a
[`Record`](../../src/vectra/api/records.py) from the catalog.
The RTL add-on specializes it as [`RtlPackage`](../../addons/rtl/src/vectra_rtl/packages.py).
Other stages can declare their own artifact and metadata fields.

```mermaid
classDiagram
    direction LR
    Package --> Record : wraps
    Package <|-- RtlPackage
    Package <|-- _PhysicalPackage
    RtlPackage <|-- CompiledMemoryPackage
    _PhysicalPackage <|-- TechnologyLibrary
    _PhysicalPackage <|-- CompiledMemoryPackage
    Package <|-- NetlistPackage
    Package <|-- BackendResultPackage
    Package <|-- DftRtlPackage
```

In the [SoC PnR example](component-inputs.md), `CompiledMemoryPackage`
exposes GDS from an SRAM primary. `BackendResultPackage` exposes GDS from
the CPU PnR package. The stage can read `package.gds` from either wrapper.

## How the PnR stage connects the classes

The [backend declarations](../../examples/stub-flow/src/vectra_stub_flow/be/stages.py)
use one PnR stage with optional Scan Tcl.

```mermaid
classDiagram
    direction LR
    Component --> PnR : final
    StageRecipe --> PnR : stage
    PnR --> NetlistPackage : input
    PnR --> ScanTclPackage : optional
    PnR --> BackendResultPackage : result
    DftSimulation --> BackendResultPackage : requires ATPG data
```

See the [stage guide](stages.md) for the API.

## Selecting stage results for a dependency

Tools can request the CPU final or a specific stage in its history.

```mermaid
classDiagram
    direction LR
    StageRecipe : component_results
    StageRecipe : lock_components()
    StageContext --> StageRecipe : recipe
    Catalog ..> RecipeContext : context()
    RecipeContext --> Components : components
    Components : direct
    Components : topological()
    Components --> Dependency : by package name
    Dependency : ref
    Dependency : primary_stage
    Dependency : final_stage
    Dependency : dependencies
    Dependency : selected_stages
    Dependency : result()
    StageContext --|> RecipeContext
    StageContext ..> Record : publish()
```

The primary saves selections in `components.lock`. A downstream stage records
the actual inputs it used. See [the API](../api/stages.md) and
[selection rules](selection.md) for pending results and updates.
