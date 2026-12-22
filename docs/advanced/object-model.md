# Recipes, transformations and packages

```mermaid
classDiagram
    ConanFile <|-- PackageRecipe
    PackageRecipe <|-- RtlRecipe
    PackageRecipe --> Context : context_type
    PackageRecipe --> Transformation : optional binding
    Transformation --> Context : required input type
    PackageRecipe --> Interface : result formats
    Catalog --> Execution : prepare
    Execution --> Context : tool inputs
    Catalog --> Context : inspect release
    Context <|-- RtlContext
    Execution --> Result : runs transform
    Context --> Dependencies : input groups
    Dependencies --> DependencyGraph : selected runtime edges
    PackageRecipe --> Input : resolve_inputs
    Dependencies --> Package : materializes
    Package <|-- Interface
    Interface <|-- RtlSources
    Package <|-- PhysicalData
    Interface <|-- TimingModels
    Interface <|-- PhysicalLayout
    PhysicalData o-- TimingModels : requires_interfaces
    PhysicalData o-- PhysicalLayout : requires_interfaces
```

The project recipe chooses concrete inputs. Extensions supply result formats
and operations. The flow chooses the formats, context and optional transformation.
`Result` holds prepared outputs during a run. Consumers access published data through `Package`
objects. Each `Interface` defines one versioned data format. A `Package` subclass
lists the formats its consumer needs with `requires_interfaces`.
For example, `PhysicalData` in the physical extension requests both timing
and layout from the same package.

## Stub Flow tool contexts

```mermaid
classDiagram
    Context <|-- StubContext
    StubContext <|-- DesignContext
    DesignContext <|-- SynthesisContext
    DesignContext <|-- DftInsertionContext
    StubContext <|-- PnRContext
    StubContext <|-- ScanContext
    StubContext <|-- SimulationContext
    DesignContext --> SourceList : rtl.sources
    StubContext --> PhysicalInputs : from_groups
    SimulationContext --> SimulationInputs : simulation_inputs
```

Stub Flow assigns roles to direct inputs. Its contexts pass selected packages
or groups to [extension functions](../api/extensions.md#supply-inputs-to-a-tool).
Development tools and transformations share the prepared context.

[API reference](../api/README.md) · [Example](stages.md)
