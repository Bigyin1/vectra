# Compose Python extensions

[API](README.md) · [Interfaces](runtime.md#consumer-defined-readers) · [Stub Flow](../stub-flow.md)

An extension is an ordinary Python package. A flow imports the interfaces
and functions it needs. There is no registration step. The core can resolve
a Conan graph without installing the producer's Python flow.

| Distribution | Depends on | Provides |
| --- | --- | --- |
| [`vectra-rtl`](../../extensions/rtl/README.md) | Core | `RtlSources`, recipes, source list assembly and optional CLI tools |
| [`vectra-physical`](../../extensions/physical/src/vectra_physical) | Core | Netlists, layout and timing interfaces, graph queries |
| [`vectra-dft`](../../extensions/dft/src/vectra_dft) | Core | `DftRtl`, `ScanTcl`, `DftSimulation` and scan ancestry checks |
| [`vectra-cells`](../../extensions/cells/src/vectra_cells) | Core, RTL, physical | Memory and library recipes, physical inputs for tools |

The table shows dependencies within the Vectra workspace. In this checkout
`uv sync --frozen` installs the development environment. Use
`uv build --all-packages` to build separate wheels for deployment.

## Query a dependency graph

A tool that only needs Liberty can import one extension. Pass the input
group that the tool is allowed to see.

```python
import vectra_physical as physical

models = physical.libraries(ctx.build_inputs, corner="ss", transitive=True)
liberty = [model.liberty for model in models]
```

By default, `libraries()` and `layouts()` inspect direct inputs. With
`transitive=True` they also follow runtime dependencies in dependency order.
A shared dependency appears once. The corner filter uses metadata before
fetching archives. A parent without the requested corner can still have
matching children. Omit `corner` to include unlabelled timing models.

## Supply inputs to a tool

The [example flow](../../examples/stub-flow/src/vectra_stub_flow/common/stage.py)
chooses the macro results. `vectra_cells.physical_inputs` adds direct compiled
memories and technology libraries from the same context. The returned
`PhysicalInputs` groups Liberty, LEF and GDS paths in consistent order.

```python
from vectra_cells import physical_inputs
from vectra_physical import PnRResult

inputs = physical_inputs(ctx, macros=ctx.build_inputs.all(PnRResult))
macro_lefs = inputs.lef.macros
library_lefs = inputs.lef.libraries
```

A different flow can construct `PhysicalInputs(macros=..., libraries=...)`
directly from its own `PhysicalData` subclasses.

## Combine independently developed interfaces

The PnR tool reads a physical netlist and an optional scan script. The DFT
helper accepts a generic package and checks its identity in the script's
build history. Multiple scripts or unrelated results raise `InvalidPackage`.

```python
from vectra_dft import scan_tcl
from vectra_physical import Netlist

netlist = ctx.build_inputs.one(Netlist)
scan = scan_tcl(ctx, netlist)
script = scan.scan_tcl if scan else None
```

The two distributions can evolve independently. The flow owns its commands,
transformations, naming conventions and pin policy.

## Use a recipe without Stub Flow

```python
from vectra_cells.recipes import CompiledMemoryRecipe


class Recipe(CompiledMemoryRecipe):
    name = "sram-256x32"
    version = "1.0"
    rtl_models = ("sram_256x32.sv",)
    requires = ("techlib/1.0",)
```

See the [SRAM project](../../examples/stub-flow/projects/sram-256x32)
for the expected file layout. `TechnologyLibraryRecipe` and
`CompiledMemoryRecipe` publish RTL and physical data in one Conan package.

## Migrating an existing example

Import physical and DFT interfaces from `vectra_physical` and `vectra_dft`.
Use `vectra_cells` for `CompiledMemory` and `TechnologyLibrary` and
`vectra_cells.recipes` for their recipe bases. The independent extensions use these IDs.

| Former ID | Current ID |
|---|---|
| `stub.netlist` | `vectra.physical.netlist` |
| `stub.layout` | `vectra.physical.routed-design` |
| `stub.dft-rtl` | `vectra.dft.rtl` |
| `stub.scan-tcl` | `vectra.dft.scan-tcl` |
| `stub.dft-simulation` | `vectra.dft.simulation` |
| `stub.memory` | `vectra.cells.memory` |
| `stub.techlib` | `vectra.cells.library` |

There are no aliases for the old IDs. Republish affected inputs in dependency
order and refresh consumer locks before publishing their results. Interface
format versions and the IDs `vectra.rtl`, `vectra.timing` and
`vectra.physical.layout` stay unchanged.
