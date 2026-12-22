# Vectra documentation

[Repository overview](../README.md)

## Essentials

- [How a flow works](flow-design.md) — choose a recipe and decide where to declare dependencies.
- [Generate an FPGA with Dart and ROHD](../examples/aegis-flow/README.md) — publish generated RTL and exercise the physical and bitstream flows.
- [Follow an SoC through the flow](stub-flow.md) — see how several tools use results from the same dependencies.
- [Everyday commands](cli.md) — lock dependencies, inspect the graph and use local checkouts.
- [Project settings](configuration.md) — configure `vectra.yaml` and logging.

## RTL

[Run a first RTL check](rtl/README.md) in a local project or use the Python API directly.

| Task | Guide |
| --- | --- |
| Select files, tops and dependency targets | [`sources.yaml`](rtl/sources-yaml.md) |
| Select variants or handle encrypted and black box models | [Conditional inputs and models](rtl/variants.md) |
| Control package order, compilation units and include search | [Compilation](rtl/compilation.md) |
| Validate a design or investigate a failed check | [Slang and its report](rtl/slang.md) |

## Advanced flow development

- [Compose Python extensions](api/extensions.md) — reuse interfaces, context helpers and graph queries across flows.

[Explore the class diagrams](advanced/object-model.md) for recipes, tool contexts and package wrappers.

[Build a flow](advanced/README.md) with reusable [CLI commands](advanced/cli.md),
[transformations](advanced/stages.md) and [the SoC example](advanced/stub-run.md).

## Python API

[Browse the API reference](api/README.md) by task or module.
Start with [recipes](api/recipes.md) to declare a package,
[contexts](api/runtime.md) to run a tool, or [the catalog](api/catalog.md)
to read published results.

## Project internals

- [Architecture and decisions](plan.md)
- [Development, testing and code map](development.md)
