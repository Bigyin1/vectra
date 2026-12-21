# Recipes, transformations and packages

```mermaid
classDiagram
    ConanFile <|-- PackageRecipe
    PackageRecipe <|-- RtlRecipe
    PackageRecipe --> Context : context_type
    PackageRecipe --> Package : result
    Catalog --> Execution : prepare
    Execution --> Context : tool inputs
    Catalog --> Context : inspect release
    Context <|-- RtlContext
    Execution --> Result : runs transform
    Context --> Dependencies : input groups
    PackageRecipe --> Input : resolve_inputs
    Dependencies --> Package : materializes
    Package <|-- Interface
    Interface <|-- RtlSources
    Package <|-- PhysicalData
    Interface <|-- TimingModels
    Interface <|-- PhysicalLayout
    PhysicalData o-- TimingModels : timing
    PhysicalData o-- PhysicalLayout : physical
```

The recipe author chooses the inputs. The flow author supplies the result
class, context and optional transformation. `Result` holds prepared
outputs during a run. Consumers access published data through `Package`
objects. Each `Interface` defines one versioned data format. A `Package` subclass
binds the formats its consumer needs.
For example, Stub Flow's `PhysicalData` requests both timing and layout from
the same package. The RTL classes come from the optional extension.

[API reference](../api/README.md) · [Example](stages.md)
