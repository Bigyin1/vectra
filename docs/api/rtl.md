# RTL and Slang

[API reference](README.md) · [RTL quickstart](../rtl/README.md) · [Source manifest](../rtl/sources-yaml.md)

## source_list

`vectra_rtl.source_list(catalog, project, top=None, *, target=None, context=BuildContext(), resolver=DEFAULT_RESOLVER, config=None)`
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
inputs = rtl.sources(synth_ctx, root=design, target="synth")
```

For published model path variables, supply an RTL interface with a
[consumer hook](recipes.md#rtlrecipe) in the recipe's direct `Input`.

## Select RTL dependencies

`RtlResolver` attaches a flow's adapter and traversal choices to one call.
The built-in reader follows runtime dependencies that provide `vectra.rtl`
with a Git checkout or packaged models under `rtl/`. A branch without
a supported format ends there. The root is always a native RTL project.

```python
from vectra_rtl import RtlResolver
from vectra_cells import MemoryModel


def memory(package):
    return package.has_interface(MemoryModel)


policy = RtlResolver(select=lambda p: not memory(p), stop_at=memory)
inputs = ctx.sources(target="synth", resolver=policy)
```

Both callbacks inspect dependency metadata before Vectra fetches archives.
Leave file access to providers. The defaults select all supported nodes
and continue through them. Conan still resolves versions for the full graph.

| `select(p)` | `stop_at(p)` | Files of p | Visit children |
|---|---|---|---|
| True | False | Include | Yes |
| False | False | Omit | Yes |
| True | True | Include | No |
| False | True | Omit | No |

A shared child remains available on other paths. Omitted nodes pass the
requested target to their children. Supply `blackboxes(package)` to return
a tuple of module names for an omitted dependency. See the [Stub Flow
policy](../../examples/stub-flow/src/vectra_stub_flow/rtl/policy.py).

### Adapt another format

An `RtlProvider` declares an `interface` class and implements
`sources(package, *, target, context)`. Return a local `SourceList` with
only this dependency's files and options. The resolver applies the root's
target overrides and merges all contributions
in dependency order. A provider with its own file layout supplies its
own include paths. The flow explicitly installs each adapter in Python.

```python
from examples.analog.rtl import AnalogModels
from vectra_rtl import RtlResolver

resolver = RtlResolver(providers=(AnalogModels(),))
inputs = ctx.sources(target="sim", resolver=resolver)
```

Declare `analog-pll/1.0` as a runtime dependency with Conan `requires` or
yield `Input("analog-pll/1.0", BehavioralModel, "runtime")` from the flow's
`resolve_inputs()`. The provider interprets data on an existing edge.
Registering it does not add dependencies.

The [PLL recipe](../../examples/analog/__init__.py) publishes a behavioral
model and a SPICE netlist. Its [consumer adapter](../../examples/analog/rtl.py)
reads only the behavioral model. Explicit providers take precedence over
native RTL reading. Multiple matches or an incompatible version fail
before fetching the selected archives. The protocol is local to Python.
No capability ID or Python implementation travels with the Conan package.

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
| `files_for(*refs)` | Compilation files for selected resolved references, in final tool order |
| `incdirs`, `defines`, `vlibs` | Include directories, preprocessor definitions and Verilog library files or directories |
| `target`, `tops`, `context` | The selected mode, elaboration roots and flow options |
| `single_unit` | Shared or separate compilation units |
| `dependencies`, `omitted_dependencies` | Resolved references of included and explicitly omitted nodes. Descendants behind a cut are absent unless reached separately. |
| `excluded_files`, `blackboxes` | Explicit exclusions and module names or patterns used for validation |
| `blackbox_files`, `blackbox_vlibs` | Inputs retained for the real tool and skipped during analysis |

To obtain all dependency files in final order, call
`inputs.files_for(*inputs.dependencies)`. Include directories, defines
and Verilog libraries belong to the full input list.

See [compilation rules](../rtl/compilation.md) and [model handling](../rtl/variants.md).

## RtlSources

`RtlSources(record)` reads the `vectra.rtl` format. A local `Package` reader
can require it alongside other interfaces. `ref`, `files` and `source` describe the supplied record. Optional `metadata` is an
`RtlMetadata` object whose `top` identifies a fixed logical design top.

- `sources(catalog, module=None, *, target=None, context=BuildContext(), resolver=DEFAULT_RESOLVER, lockfile=None, config=None)`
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
