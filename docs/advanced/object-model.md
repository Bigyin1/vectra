# Recipes, transformations and packages

```mermaid
classDiagram
    ConanFile <|-- PackageRecipe
    PackageRecipe <|-- RtlRecipe
    PackageRecipe --> "0..1" Stage : declares
    Stage --> StageContext : opens
    Stage --> Package : result class
    StageContext <|-- RtlContext
    StageContext --> StageResult : run
    StageContext --> Dependencies : reads
    Dependencies --> Package : materializes
    Package <|-- RtlPackage
```

The recipe author chooses the inputs. The flow author supplies the result
class, context and optional transformation. `StageResult` holds prepared
outputs during a run. Consumers access published data through `Package`
objects. The RTL classes come from the optional add-on.

[API reference](../api/README.md) · [Example](stages.md)
