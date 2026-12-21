# RTL and Slang

[API reference](README.md) · [RTL quickstart](../rtl/README.md) · [Source manifest](../rtl/sources-yaml.md)

## source_list

`vectra_rtl.source_list(catalog, project, top=None, *, target=None, context=BuildContext(), exclude_macros=False, config=None)`
prepares a `SourceList` for a tool. Pass a working RTL recipe with its
`conan.lock` or a published `Ref`. The top overrides the suggested tops.
An omitted target selects `default`. An undeclared standard target falls
back to the local default while retaining the requested mode for dependencies.

```python
from vectra.api.catalog import Catalog
from vectra.api.records import Ref
from vectra_rtl import BuildContext, source_list
from vectra_rtl import SourceList


def release_inputs(catalog: Catalog, ref: Ref, top: str) -> SourceList:
    return source_list(
        catalog,
        ref,
        top,
        target="verif",
        context=BuildContext(simulation_mode="rtl"),
    )
```

For a working recipe, `source_list()` and the `slang` command use
`Catalog.prepare()` to check the declared input types and run
`validate_inputs()` before collecting sources. Tools that already have a
context can call `ctx.sources()` to reuse its validated graph.

`BuildContext` is an immutable mapping of flow option names to strings.
It selects manifest cases without changing Conan package IDs.
`RtlTarget` supplies the standard names `default`, `lint`, `synth`, `fpga`,
`sim` and `verif`. A custom target is a string declared in the manifest.

Use the RTL extension directly from a tool context. Both calls reuse the
existing resolution and file cache.

```python
from vectra_rtl import rtl

simulation = rtl.sources(rtl_ctx, target="sim")
design = synth_ctx.build_inputs["demo-cpu--rtl"]
inputs = rtl.sources(synth_ctx, root=design, target="synth", exclude_macros=True)
```

For published model path variables, supply an RTL interface with a
[consumer hook](recipes.md#rtlrecipe) in the recipe's direct `Input`.

## Select RTL dependencies

```python
from vectra_rtl.filters import has_rtl_inputs, is_macro_package, rtl_kind_of

rtl = ctx.dependencies.topological(
    select=has_rtl_inputs,
    stop_at=lambda package: not has_rtl_inputs(package) or is_macro_package(package),
    metadata_only=True,
)
for package in rtl:
    print(package.ref, rtl_kind_of(package))
```

This lists RTL inputs up to and including macro boundaries. The filters
read the producer's `rtl_kind` and declared contents. A technology library
can contribute packaged models without inheriting `RtlSources`.
`is_macro_package` matches hard macros and compiled memories.

For compilation use `ctx.sources(target="synth", exclude_macros=True)`.
It retains the macro references in `SourceList.macros` and skips their files
and private subtrees. Inputs reached on another RTL path remain available.
Conan resolves the full runtime graph before file selection. Conflicting
versions of the same RTL package still fail with `exclude_macros=True`.
A macro's private PnR selection stays in its own transformation chain.

## Simulation

Prepare a working RTL context with
`ctx = catalog.prepare(recipe, expected=RtlContext).context`.
Use `ctx.sources(target="sim")` or `source_list(catalog, recipe, target="sim")`.
Both return one shared list of files and the tuple of local tops selected by
the target. See [testbench discovery](../rtl/sources-yaml.md#testbench-discovery).

A flow can compile the inputs once and launch each selected top separately.
This example requires a declared `sim` target, as in the stub flow.

```python
inputs = ctx.sources(target="sim")
if inputs.target != "sim":
    raise ValueError("Declare sim in sources.yaml")
if not inputs.tops:
    raise ValueError("Pass a top or configure sim.tops")
simulator.compile(inputs)
for top in inputs.tops:
    simulator.run(top)
```

Use `ctx.sources("fifo_tb", target="sim")` for one run. Define a separate
target for benches that require different files, defines or dependency targets.

## SourceList

`SourceList(files, target, ...)` is the immutable input to an EDA tool.
Use the values in their supplied order.

| Fields | Use |
| --- | --- |
| `files`, `package_files` | Compile the ordered files once. The second tuple identifies files declaring SystemVerilog packages within the list. |
| `soft_ip_files` | Compilation paths from selected soft IP dependencies in tool order, including transitive dependencies. Excludes the current component and model packages. |
| `incdirs`, `defines`, `vlibs` | Include directories, preprocessor definitions and Verilog library files or directories |
| `target`, `tops`, `context` | The selected mode, elaboration roots and flow options |
| `single_unit` | Shared or separate compilation units |
| `macros`, `macro_inputs` | With `exclude_macros=True`, references to excluded macro branches and their `MacroInput(kind, package_id)` metadata |
| `excluded_files`, `blackboxes` | Explicit exclusions and module names or patterns used for validation |
| `blackbox_files`, `blackbox_vlibs` | Inputs retained for the real tool and skipped during analysis |

For a working RTL component, use the existing `RtlContext` to collect
only soft IP files up to the macro boundaries.

```python
inputs = ctx.sources(target="synth", exclude_macros=True)
files = inputs.soft_ip_files
```

A downstream stage with a direct RTL input can call
`vectra_rtl.context.dependency_sources(ctx, rtl, target="synth", exclude_macros=True)`
and use the same property. The tuple is a subset of `inputs.files`.
Include directories, defines and Verilog libraries belong to the full input list.

See [compilation rules](../rtl/compilation.md) and [model handling](../rtl/variants.md).

## RtlSources

`RtlSources(record)` reads the `vectra.rtl` format. A composite `Package` can include it with `rtl = RtlSources.bind()`. RTL discovery reads its `rtl_kind`. `ref`, `rtl_kind`,
`files` and `source` describe the supplied record. Optional `metadata` is an
`RtlMetadata` object whose `top` identifies a fixed logical design top.

- `sources(catalog, module=None, *, target=None, context=BuildContext(), exclude_macros=False, lockfile=None, config=None)`
  prepares this release's source list. Use `lockfile` to apply a consumer's lock.

Read direct dependencies through `ctx.dependencies`. For a published design,
`catalog.context(design.ref).dependencies.one(LibraryRtl)` selects the
technology library by its published RTL and library interfaces. Import
`LibraryRtl` from `vectra_cells.rtl`.

## sort_packages

`vectra_rtl.sort_packages(sources)` returns a `SourceList` sorted by package
imports within each File Set. A directly constructed list forms one group.
See [ordering rules](../rtl/compilation.md#sort-packages-only).

Register the optional [Slang check](../rtl/slang.md) with
`vectra_rtl.cli.add_slang_command(app)`.
