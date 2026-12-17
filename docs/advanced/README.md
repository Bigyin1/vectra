# Building a flow

[Documentation](../README.md) · [Core concepts](../flow-design.md)

Start with a tool that consumes resolved inputs. For RTL, call
[`source_list`](../rtl/README.md#use-the-python-api) and pass its files,
include directories, libraries and defines to your tool. Add a stage when
another tool or team needs a versioned result.

## Public API

Follow the [class diagrams](object-model.md) from a project recipe to the tool
that runs it and the package a downstream stage reads.

| Module | Responsibility |
| --- | --- |
| `vectra.api.catalog` | Load a recipe or retrieve a published package by reference. |
| `vectra.api.recipes` | Declare primary packages, direct inputs and alternative stages with `one_of`. |
| `vectra.api.runtime` | Access typed dependencies, run tools and validate outputs. |
| `vectra.api.stages` | Select a compatible implementation and freeze its history. |
| `vectra.api.rtl` and `vectra.api.slang` | Prepare RTL inputs and run explicit compilation checks. |
| `vectra.tools.cli` | Register [reusable Typer commands](cli.md). |

## Choose the next step

1. [Build a CLI](cli.md) to share configuration and Conan access across commands.
2. [Implement a stage](stages.md) to turn typed inputs into named output files.
3. [Select stage results](selection.md) when a dependency offers more than one implementation.
4. [Use another component’s results](component-inputs.md) in a stage or local tool.

The [stub flow](../stub-flow.md) demonstrates all four with local tool stubs.
