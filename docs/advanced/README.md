# Building a flow

[Documentation](../README.md) · [Core concepts](../flow-design.md)

Start with a tool that consumes resolved inputs. For RTL, call
[`source_list`](../rtl/README.md#use-the-python-api) and pass its files,
include directories, libraries and defines to your tool. Add a stage when
another tool or team needs a versioned result.

See the [Python API reference](../api/README.md) for classes, functions and
return values. The [class diagrams](object-model.md) show how the objects
connect in a working flow.

## Choose the next step

1. [Build a CLI](cli.md) to share configuration and Conan access across commands.
2. [Implement a stage](stages.md) to turn typed inputs into named output files.
3. [Select stage results](selection.md) when a dependency offers more than one implementation.
4. [Use another component’s results](component-inputs.md) in a stage or local tool.

The [stub flow](../stub-flow.md) demonstrates all four with local tool stubs.
