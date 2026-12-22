# How a flow works

[Overview](../README.md) · [SoC example](stub-flow.md) · [Python API](api/README.md)

A flow is an optional collection of Python conventions, recipes and
commands. The graph comes from the dependencies of each Conan recipe.
Start with a [standalone tool](api/extensions.md#use-synthesis-without-a-flow).
Share a flow when projects need the same rules for choosing inputs,
validating earlier results or running commands.

## Choose a recipe

Start with `PackageRecipe`. Give the recipe a Conan name and version.
A flow can classify [typed inputs](api/recipes.md#typed-inputs) as runtime,
build or development dependencies.
Use `artifacts` for files already available on disk. A flow's base recipe
chooses the result class with `result`, the tool context with `context_type`
and an optional generator with `transform`. Only the Conan references
in the recipe determine what gets resolved.

For instance, a synthesis recipe may require RTL directly or choose a DFT
package containing modified RTL. Its flow checks which input was supplied
and runs the appropriate tool. Any number of consumers can use the same
package. They can live in separate Git repositories.

## Share stage inputs with development tools

```python
from vectra.api.catalog import Catalog
from vectra_physical import Netlist

catalog = Catalog()
recipe = catalog.read_recipe("backend/pnr/conanfile.py")
execution = catalog.prepare(recipe)
ctx = execution.context
netlist = ctx.build_inputs.one(Netlist)
print(netlist.netlist)
```

Pass `ctx` to tools. Run the transformation with `result = execution.run()`.
Inspect the local files in `result.outputs` or publish with `execution.publish(result)`.
For recipes with declared files and no transformation use `execution.publish()`.

## Choose what to publish

Run `lock` next to each recipe before publishing it. Publish dependencies
before consumers. Conan resolves the graph from the lock. Vectra exports
runtime requirements and private build requirements. Both contribute to the
package ID. The [binary history](api/recipes.md#binary-build-history) records
the build inputs of the selected configuration.
Use [shared constraints](api/recipes.md#shared-constraints) for inputs
that must agree across stages. Use `pin=True` on the input to fix its
identity. A direct `build` input with `inherit_pins=True`
carries those pins forward. Vectra checks exact revisions and package IDs
after Conan resolves the graph. For relationships such as the ancestry of a netlist, use
[validate_inputs](api/runtime.md#validate-inputs) to reject an invalid combination
before invoking a tool.

For a tool that needs extra inputs, declare development inputs and run `lock --dev`.
Open `catalog.prepare(recipe, dev=True)`. Publication requires an ordinary
execution. A pinned development input keeps its constraint.
